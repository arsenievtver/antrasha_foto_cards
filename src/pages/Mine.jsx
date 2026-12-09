import { useEffect, useState } from "react";
import { useNavigate } from "react-router-dom";
import {
	createFittingRequest,
	createGuestFittingRequest,
	fetchWardrobe,
	postInteraction,
} from "../api/client";
import PrivacyConsent from "../components/PrivacyConsent";
import UserMenu from "../components/UserMenu";
import { useAuth } from "../context/AuthContext";
import { readHandedIds, rememberHandedIds } from "../utils/handedPhotos";
import { formatPhoneMask, normalizePhoneRu } from "../utils/masks";
import { photoBrand, photoKind } from "../utils/photoMeta";
import "./Atelier.css";

function shownError(ex, fallback) {
	const msg = ex?.message || "";
	if (!msg || /session failed|failed to fetch|network/i.test(msg)) return fallback;
	return msg;
}

function isHanded(photo, localIds) {
	return Boolean(photo?.handed_over) || localIds.has(photo?.id);
}

function defaultSelected(saved, liked, localIds) {
	return new Set(
		[...saved, ...liked]
			.filter((photo) => photo?.id && !isHanded(photo, localIds))
			.map((photo) => photo.id),
	);
}

function PieceTile({ photo, selected, handed, onOpen, onToggle, eager }) {
	const brand = photoBrand(photo);
	const kind = photoKind(photo);
	return (
		<article className="atelier-card">
			<button
				type="button"
				className="atelier-check"
				aria-pressed={selected}
				aria-label={selected ? "Убрать из заявки" : "Добавить в заявку"}
				onClick={() => onToggle(photo.id)}
			/>
			<button type="button" className="atelier-card__open" onClick={() => onOpen(photo)}>
				<div className="atelier-card__media">
					<img
						src={photo.url}
						alt={brand || kind || "Вещь"}
						loading={eager ? "eager" : "lazy"}
						decoding="async"
						fetchPriority={eager ? "high" : "auto"}
					/>
				</div>
				{brand ? <p className="atelier-card__brand">{brand}</p> : null}
				{kind ? <p className="atelier-card__kind">{kind}</p> : null}
				{handed ? <p className="atelier-card__flag">В заявке</p> : null}
			</button>
		</article>
	);
}

export default function Mine() {
	const navigate = useNavigate();
	const { isAuthenticated, profile } = useAuth();
	const [saved, setSaved] = useState([]);
	const [liked, setLiked] = useState([]);
	const [selected, setSelected] = useState(() => new Set());
	const [dropped, setDropped] = useState(() => new Set());
	const [refreshing, setRefreshing] = useState(false);
	const [handedIds, setHandedIds] = useState(() => readHandedIds());
	const [loading, setLoading] = useState(true);
	const [error, setError] = useState("");
	const [phone, setPhone] = useState("");
	const [busy, setBusy] = useState(false);
	const [formError, setFormError] = useState("");
	const [done, setDone] = useState(false);
	const [userOpen, setUserOpen] = useState(false);
	const [active, setActive] = useState(null);

	useEffect(() => {
		let cancelled = false;
		setLoading(true);
		setError("");
		setDone(false);
		(async () => {
			try {
				const data = await fetchWardrobe();
				if (cancelled) return;
				const nextSaved = Array.isArray(data?.saved) ? data.saved : [];
				const nextLiked = Array.isArray(data?.liked) ? data.liked : [];
				const local = readHandedIds();
				setSaved(nextSaved);
				setLiked(nextLiked);
				setHandedIds(local);
				setSelected(defaultSelected(nextSaved, nextLiked, local));
				setDropped(new Set());
			} catch (ex) {
				if (!cancelled) {
					setError(shownError(ex, "Не удалось открыть отложенное"));
				}
			} finally {
				if (!cancelled) setLoading(false);
			}
		})();
		return () => {
			cancelled = true;
		};
	}, [isAuthenticated]);

	function toggle(id) {
		setDone(false);
		const turningOff = selected.has(id);
		setSelected((prev) => {
			const next = new Set(prev);
			if (next.has(id)) next.delete(id);
			else next.add(id);
			return next;
		});
		if (!liked.some((photo) => photo.id === id)) return;
		setDropped((prev) => {
			const next = new Set(prev);
			if (turningOff) next.add(id);
			else next.delete(id);
			return next;
		});
	}

	async function onRefreshLikes() {
		const ids = [...dropped];
		if (!ids.length || refreshing) return;
		setRefreshing(true);
		setFormError("");
		const gone = [];
		try {
			for (const id of ids) {
				await postInteraction({ photoId: id, action: "dislike" });
				gone.push(id);
			}
		} catch (ex) {
			setFormError(ex?.message || "Не удалось убрать из «Нравится»");
		} finally {
			if (gone.length) {
				const goneSet = new Set(gone);
				setLiked((prev) => prev.filter((photo) => !goneSet.has(photo.id)));
				setSelected((prev) => {
					const next = new Set(prev);
					gone.forEach((id) => next.delete(id));
					return next;
				});
				setDropped((prev) => {
					const next = new Set(prev);
					gone.forEach((id) => next.delete(id));
					return next;
				});
			}
			setRefreshing(false);
		}
	}

	async function onSubmit() {
		const ids = [...selected];
		if (!ids.length || busy) return;
		setFormError("");
		let norm = "";
		if (!isAuthenticated) {
			norm = normalizePhoneRu(phone);
			if (!norm) {
				setFormError("Укажите корректный номер телефона");
				return;
			}
		}
		setBusy(true);
		try {
			if (isAuthenticated) {
				await createFittingRequest({
					likes: 0,
					total: 0,
					photoIds: ids,
					note: "Из отложенного",
				});
			} else {
				await createGuestFittingRequest({
					phone: norm,
					note: "Из отложенного",
					photoIds: ids,
				});
			}
			const nextHanded = rememberHandedIds(ids);
			setHandedIds(nextHanded);
			const mark = (list) =>
				list.map((photo) =>
					ids.includes(photo.id) ? { ...photo, handed_over: true } : photo,
				);
			setSaved(mark);
			setLiked(mark);
			setSelected(new Set());
			setDone(true);
		} catch (ex) {
			setFormError(ex.message || "Не удалось отправить заявку");
		} finally {
			setBusy(false);
		}
	}

	const count = selected.size;
	const hasItems = saved.length > 0 || liked.length > 0;
	const empty = !loading && !error && !hasItems;
	const initial = profile?.display_name?.trim()?.[0] || "";

	return (
		<div className={active ? "atelier-page atelier-page--sheet" : "atelier-page"}>
			<header className="atelier-header">
				<button
					type="button"
					className="atelier-header__back"
					aria-label="На главную"
					onClick={() => navigate("/")}
				>
					←
				</button>
				<h1 className="atelier-header__title">Моё</h1>
				<button
					type="button"
					className={initial ? "atelier-account atelier-account--named" : "atelier-account"}
					onClick={() => setUserOpen(true)}
				>
					{initial || (isAuthenticated ? "Профиль" : "Войти")}
				</button>
			</header>
			<p className="atelier-lead">
				Отложенное и то, что понравилось. Из этого можно оставить заявку на примерку.
			</p>
			{hasItems ? (
				<div className="atelier-links">
					<button type="button" onClick={() => navigate("/collection/female")}>
						Женская коллекция
					</button>
					<button type="button" onClick={() => navigate("/collection/male")}>
						Мужская коллекция
					</button>
				</div>
			) : null}
			<div className="atelier-scroll">
				{loading ? <p className="atelier-status">Загрузка…</p> : null}
				{error ? <p className="atelier-error">{error}</p> : null}
				{empty ? (
					<div className="atelier-empty">
						<p>Пока пусто.</p>
						<button type="button" onClick={() => navigate("/collection/female")}>
							Женская коллекция
						</button>
						<button type="button" onClick={() => navigate("/collection/male")}>
							Мужская коллекция
						</button>
					</div>
				) : null}
				{saved.length > 0 ? (
					<section className="atelier-section" aria-label="Отложено">
						<h2 className="atelier-section__title">Отложено</h2>
						<div className="atelier-grid">
							{saved.map((photo, index) => (
								<PieceTile
									key={photo.id}
									photo={photo}
									eager={index < 4}
									selected={selected.has(photo.id)}
									handed={isHanded(photo, handedIds)}
									onOpen={setActive}
									onToggle={toggle}
								/>
							))}
						</div>
					</section>
				) : null}
				{liked.length > 0 ? (
					<section className="atelier-section" aria-label="Нравится">
						<div className="atelier-section__head">
							<h2 className="atelier-section__title">Нравится</h2>
							{dropped.size > 0 ? (
								<button
									type="button"
									className="atelier-refresh"
									disabled={refreshing}
									onClick={onRefreshLikes}
								>
									{refreshing ? "Обновляем…" : "Обновить"}
								</button>
							) : null}
						</div>
						<div className="atelier-grid">
							{liked.map((photo, index) => (
								<PieceTile
									key={photo.id}
									photo={photo}
									eager={saved.length === 0 && index < 4}
									selected={selected.has(photo.id)}
									handed={isHanded(photo, handedIds)}
									onOpen={setActive}
									onToggle={toggle}
								/>
							))}
						</div>
					</section>
				) : null}
			</div>
			{!loading && !error && hasItems ? (
				<div className="atelier-dock">
					{done ? (
						<p className="atelier-dock__ok">
							Заявка принята. Подготовим эти вещи к примерке.
						</p>
					) : (
						<>
							<p className="atelier-dock__hint">
								{isAuthenticated
									? "Позвоним по номеру из профиля: бутик на Радищева, 37 или выезд к вам."
									: "Бутик на Радищева, 37 или выезд к вам. Позвоним, чтобы согласовать время."}
							</p>
							{!isAuthenticated ? (
								<label className="atelier-field">
									Телефон
									<input
										inputMode="tel"
										autoComplete="tel"
										placeholder="+7 (999) 123-45-67"
										value={phone}
										onChange={(event) => setPhone(formatPhoneMask(event.target.value))}
									/>
								</label>
							) : null}
							{formError ? <p className="atelier-dock__err">{formError}</p> : null}
							{!isAuthenticated ? <PrivacyConsent /> : null}
							<button
								type="button"
								className="atelier-submit"
								disabled={busy || count === 0}
								onClick={onSubmit}
							>
								{busy
									? "Отправляем…"
									: count > 0
										? `Заявка на примерку · ${count}`
										: "Выберите вещи"}
							</button>
						</>
					)}
				</div>
			) : null}
			{active ? (
				<div className="atelier-sheet" role="presentation" onClick={() => setActive(null)}>
					<div
						className="atelier-sheet__panel"
						role="dialog"
						aria-modal
						aria-label={photoBrand(active) || "Вещь"}
						onClick={(event) => event.stopPropagation()}
					>
						<div className="atelier-sheet__photo">
							<img src={active.url} alt="" />
						</div>
						<div className="atelier-sheet__body">
							{photoBrand(active) ? (
								<p className="atelier-sheet__brand">{photoBrand(active)}</p>
							) : null}
							<p className="atelier-sheet__kind">{photoKind(active) || "Вещь"}</p>
							<button
								type="button"
								className="atelier-sheet__close"
								onClick={() => setActive(null)}
							>
								Закрыть
							</button>
						</div>
					</div>
				</div>
			) : null}
			<UserMenu hideTrigger open={userOpen} onOpenChange={setUserOpen} />
		</div>
	);
}
