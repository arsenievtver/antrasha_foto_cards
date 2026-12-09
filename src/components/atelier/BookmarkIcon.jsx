export default function BookmarkIcon({ filled = false }) {
	return (
		<svg viewBox="0 0 16 16" aria-hidden>
			<path
				fill={filled ? "currentColor" : "none"}
				stroke="currentColor"
				strokeWidth="1.3"
				strokeLinejoin="round"
				d="M4.2 2.4h7.6v11.2L8 10.6 4.2 13.6Z"
			/>
		</svg>
	);
}
