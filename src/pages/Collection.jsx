import { useEffect, useState } from "react";
import { useNavigate, useParams } from "react-router-dom";
import { fetchWardrobe, loadCollection, postInteraction } from "../api/client";
import { photoBrand, photoKind } from "../utils/photoMeta";
import "./Atelier.css";

const PAGE = 24;

function shownError(ex, fallback) {
	const msg = ex?.message || "";
	if (!msg || /session failed|failed to fetch|network/i.test(msg)) return fallback;
	return msg;
}

const TITLES = {
	female: "Женская коллекция",
	male: "Мужская коллекция",
};

function PickMark() {
	return (
		<svg className="atelier-header__mark" viewBox="0 0 16 16" aria-hidden>
			<path
				fill="currentColor"
				d="M8 1.15 9.35 5.7 14.15 5.9 10.45 8.7 11.7 13.35 8 10.75 4.3 13.35 5.55 8.7 1.85 5.9 6.65 5.7Z"
			/>
		</svg>
	);
}

function MineMark() {
	return (
		<svg className="atelier-header__mark" viewBox="0 0 16 16" aria-hidden>
			<path
				fill="none"
				stroke="currentColor"
				strokeWidth="1.3"
				strokeLinejoin="round"
				d="M4.2 2.4h7.6v11.2L8 10.6 4.2 13.6Z"
			/>
		</svg>
	);
}

function PieceCard({ photo, saved, onOpen, eager }) {
	const brand = photoBrand(photo);
	const kind = photoKind(photo);
	return (
		<article className="atelier-card">
			<button type="button" className="atelier-card__open" onClick={() => onOpen(photo)}>
				<div className="atelier-card__media">
					<img
						src={photo.url}
						alt={brand || kind || "Вещь из коллекции"}
						loading={eager ? "eager" : "lazy"}
						decoding="async"
						fetchPriority={eager ? "high" : "auto"}
					/>
					{saved ? <span className="atelier-card__pip">Отложено</span> : null}
				</div>
				{brand ? <p className="atelier-card__brand">{brand}</p> : null}
				{kind ? <p className="atelier-card__kind">{kind}</p> : null}
			</button>
		</article>
	);
}

function PieceSheet({ photo, saved, disliked, busy, error, onClose, onToggleSave, onNope }) {
	const brand = photoBrand(photo);
	const kind = photoKind(photo);
	return (
		<div className="atelier-sheet" role="presentation" onClick={onClose}>
			<div
				className="atelier-sheet__panel"
				role="dialog"
				aria-modal
				aria-label={brand || kind || "Вещь"}
				onClick={(event) => event.stopPropagation()}
			>
				<div className="atelier-sheet__photo">
					<img src={photo.url} alt="" />
				</div>
				<div className="atelier-sheet__body">
					{brand ? <p className="atelier-sheet__brand">{brand}</p> : null}
					<p className="atelier-sheet__kind">{kind || "Вещь"}</p>
					<div className="atelier-sheet__actions">
						<button
							type="button"
							className="atelier-sheet__primary"
							disabled={busy}
							onClick={onToggleSave}
						>
							{saved ? "Убрать из отложенного" : "Отложить"}
						</button>
						<button
							type="button"
							className="atelier-sheet__quiet"
							disabled={busy || disliked}
							onClick={onNope}
						>
							Не моё
						</button>
						<button type="button" className="atelier-sheet__close" onClick={onClose}>
							Закрыть
						</button>
					</div>
					{error ? <p className="atelier-sheet__err">{error}</p> : null}
				</div>
			</div>
		</div>
	);
}

export default function Collection() {
	const { gender: rawGender } = useParams();
	const gender = rawGender === "male" || rawGender === "female" ? rawGender : null;
	const navigate = useNavigate();
	const [photos, setPhotos] = useState([]);
	const [savedIds, setSavedIds] = useState(() => new Set());
	const [dislikedIds, setDislikedIds] = useState(() => new Set());
	const [hasMore, setHasMore] = useState(false);
	const [loading, setLoading] = useState(true);
	const [moreBusy, setMoreBusy] = useState(false);
	const [error, setError] = useState("");
	const [active, setActive] = useState(null);
	const [busy, setBusy] = useState(false);
	const [sheetError, setSheetError] = useState("");

	useEffect(() => {
		if (!gender) {
			navigate("/", { replace: true });
			return undefined;
		}
		let cancelled = false;
		setLoading(true);
		setError("");
		setPhotos([]);
		setActive(null);
		(async () => {
			try {
				const [feed, wardrobe] = await Promise.all([
					loadCollection(gender, { limit: PAGE }),
					fetchWardrobe().catch(() => null),
				]);
				if (cancelled) return;
				const list = Array.isArray(feed?.photos) ? feed.photos : [];
				setPhotos(list);
				setHasMore(Number(feed?.meta?.has_more_unseen) > 0 && list.length > 0);
				if (wardrobe) {
					setSavedIds(new Set((wardrobe.saved || []).map((item) => item.id)));
					setDislikedIds(new Set(wardrobe.disliked_ids || []));
				}
			} catch (ex) {
				if (!cancelled) {
					setError(shownError(ex, "Не удалось открыть коллекцию"));
				}
			} finally {
				if (!cancelled) setLoading(false);
			}
		})();
		return () => {
			cancelled = true;
		};
	}, [gender, navigate]);

	async function onMore() {
		if (!gender || moreBusy) return;
		setMoreBusy(true);
		setError("");
		try {
			const feed = await loadCollection(gender, {
				limit: PAGE,
				excludePhotoIds: photos.map((photo) => photo.id),
			});
			const list = Array.isArray(feed?.photos) ? feed.photos : [];
			setPhotos((prev) => {
				const seen = new Set(prev.map((photo) => photo.id));
				const extra = list.filter((photo) => photo?.id && !seen.has(photo.id));
				return extra.length ? [...prev, ...extra] : prev;
			});
			setHasMore(Number(feed?.meta?.has_more_unseen) > 0 && list.length > 0);
		} catch (ex) {
			setError(shownError(ex, "Не удалось загрузить ещё"));
		} finally {
			setMoreBusy(false);
		}
	}

	async function onToggleSave() {
		if (!active || busy) return;
		const saved = savedIds.has(active.id);
		setBusy(true);
		setSheetError("");
		try {
			await postInteraction({
				photoId: active.id,
				action: saved ? "unfavorite" : "favorite",
			});
			setSavedIds((prev) => {
				const next = new Set(prev);
				if (saved) next.delete(active.id);
				else next.add(active.id);
				return next;
			});
		} catch (ex) {
			setSheetError(ex.message || "Не удалось отложить");
		} finally {
			setBusy(false);
		}
	}

	async function onNope() {
		if (!active || busy || dislikedIds.has(active.id)) return;
		setBusy(true);
		setSheetError("");
		try {
			await postInteraction({ photoId: active.id, action: "dislike" });
			if (savedIds.has(active.id)) {
				await postInteraction({ photoId: active.id, action: "unfavorite" });
			}
			setDislikedIds((prev) => new Set(prev).add(active.id));
			setSavedIds((prev) => {
				if (!prev.has(active.id)) return prev;
				const next = new Set(prev);
				next.delete(active.id);
				return next;
			});
		} catch (ex) {
			setSheetError(ex.message || "Не удалось сохранить отметку");
		} finally {
			setBusy(false);
		}
	}

	if (!gender) return null;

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
				<h1 className="atelier-header__title">{TITLES[gender]}</h1>
				<div className="atelier-header__actions">
					<button
						type="button"
						className="atelier-header__pick"
						onClick={() => navigate(`/swipe/${gender}`)}
					>
						<PickMark />
						Подобрать
					</button>
					<button
						type="button"
						className="atelier-header__mine"
						onClick={() => navigate("/mine")}
					>
						<MineMark />
						Моё
					</button>
				</div>
			</header>
			<p className="atelier-lead">Отложите вещь — подготовим её к примерке.</p>
			<div className="atelier-scroll">
				{loading ? <p className="atelier-status">Загрузка…</p> : null}
				{error ? <p className="atelier-error">{error}</p> : null}
				{!loading && !error && photos.length === 0 ? (
					<p className="atelier-status">В этой коллекции пока нет фотографий.</p>
				) : null}
				<div className="atelier-grid">
					{photos.map((photo, index) => (
						<PieceCard
							key={photo.id}
							photo={photo}
							eager={index < 4}
							saved={savedIds.has(photo.id)}
							onOpen={(item) => {
								setSheetError("");
								setActive(item);
							}}
						/>
					))}
				</div>
				{hasMore ? (
					<button type="button" className="atelier-more" disabled={moreBusy} onClick={onMore}>
						{moreBusy ? "Загрузка…" : "Ещё"}
					</button>
				) : null}
			</div>
			{active ? (
				<PieceSheet
					photo={active}
					saved={savedIds.has(active.id)}
					disliked={dislikedIds.has(active.id)}
					busy={busy}
					error={sheetError}
					onClose={() => setActive(null)}
					onToggleSave={onToggleSave}
					onNope={onNope}
				/>
			) : null}
		</div>
	);
}
