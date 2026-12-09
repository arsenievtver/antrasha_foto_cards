import { useEffect } from "react";
import { photoBrand, photoKind } from "../../utils/photoMeta";
import BookmarkIcon from "./BookmarkIcon";
import ZoomPhoto from "./ZoomPhoto";

function CloseIcon() {
	return (
		<svg viewBox="0 0 16 16" aria-hidden>
			<path
				d="M4 4l8 8M12 4L4 12"
				fill="none"
				stroke="currentColor"
				strokeWidth="1.3"
			/>
		</svg>
	);
}

export default function PieceSheet({
	photo,
	saved = false,
	disliked = false,
	busy = false,
	error = "",
	onClose,
	onToggleSave,
	onNope,
}) {
	const brand = photoBrand(photo);
	const kind = photoKind(photo);
	const showBody = Boolean(brand || kind || error || onNope || (saved && onToggleSave));

	useEffect(() => {
		function onKey(event) {
			if (event.key === "Escape") onClose();
		}
		window.addEventListener("keydown", onKey);
		return () => window.removeEventListener("keydown", onKey);
	}, [onClose]);

	return (
		<div className="atelier-sheet" role="presentation">
			<div
				className="atelier-sheet__panel"
				role="dialog"
				aria-modal
				aria-label={brand || kind || "Фотография"}
			>
				<div className="atelier-sheet__photo">
					<ZoomPhoto src={photo.url} alt={brand || kind || "Из коллекции"} />
					<button type="button" className="atelier-sheet__x" aria-label="Закрыть" onClick={onClose}>
						<CloseIcon />
					</button>
					{onToggleSave ? (
						<button
							type="button"
							className={saved ? "atelier-sheet__mark is-on" : "atelier-sheet__mark"}
							aria-label={saved ? "Убрать из отложенного" : "Отложить"}
							aria-pressed={saved}
							disabled={busy}
							onClick={onToggleSave}
						>
							<BookmarkIcon filled={saved} />
						</button>
					) : null}
				</div>
				{showBody ? (
					<div className="atelier-sheet__body">
						{brand ? <p className="atelier-sheet__brand">{brand}</p> : null}
						{kind ? <p className="atelier-sheet__kind">{kind}</p> : null}
						{onNope || (saved && onToggleSave) ? (
							<div className="atelier-sheet__row">
								<p className="atelier-sheet__note">
									{saved && onToggleSave ? "Отложено к примерке." : ""}
								</p>
								{onNope ? (
									<button
										type="button"
										className="atelier-sheet__nope"
										aria-pressed={disliked}
										disabled={busy || disliked}
										onClick={onNope}
									>
										Не моё
									</button>
								) : null}
							</div>
						) : null}
						{error ? <p className="atelier-sheet__err">{error}</p> : null}
					</div>
				) : null}
			</div>
		</div>
	);
}
