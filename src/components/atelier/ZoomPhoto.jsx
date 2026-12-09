import { useEffect, useRef, useState } from "react";

const MIN = 1;
const MAX = 4;

function clamp(n, min, max) {
	return Math.min(max, Math.max(min, n));
}

function distance(a, b) {
	return Math.hypot(a.clientX - b.clientX, a.clientY - b.clientY);
}

function clampPan(x, y, scale, el) {
	if (!el || scale <= 1) return { x: 0, y: 0 };
	const maxX = (el.clientWidth * (scale - 1)) / 2;
	const maxY = (el.clientHeight * (scale - 1)) / 2;
	return { x: clamp(x, -maxX, maxX), y: clamp(y, -maxY, maxY) };
}

export default function ZoomPhoto({ src, alt = "" }) {
	const stageRef = useRef(null);
	const viewRef = useRef({ scale: 1, x: 0, y: 0 });
	const [view, setView] = useState(viewRef.current);
	const [moving, setMoving] = useState(false);

	function commit(next, movingNow) {
		const el = stageRef.current;
		const scale = next.scale <= 1.02 ? 1 : clamp(next.scale, MIN, MAX);
		const pan = clampPan(next.x, next.y, scale, el);
		const settled = scale === 1 ? { scale: 1, x: 0, y: 0 } : { scale, ...pan };
		viewRef.current = settled;
		setView(settled);
		setMoving(Boolean(movingNow) && settled.scale > 1);
	}

	useEffect(() => {
		viewRef.current = { scale: 1, x: 0, y: 0 };
		setView(viewRef.current);
		setMoving(false);
	}, [src]);

	useEffect(() => {
		const el = stageRef.current;
		if (!el) return undefined;

		const gesture = {
			type: "",
			dist: 1,
			origin: { scale: 1, x: 0, y: 0 },
			imageX: 0,
			imageY: 0,
			panX: 0,
			panY: 0,
		};
		const tap = { t: 0, x: 0, y: 0 };

		function center() {
			const rect = el.getBoundingClientRect();
			return { cx: rect.left + rect.width / 2, cy: rect.top + rect.height / 2 };
		}

		function zoomAt(clientX, clientY, nextScale, movingNow) {
			const origin = viewRef.current;
			const { cx, cy } = center();
			const scale = clamp(nextScale, MIN, MAX);
			const fx = (clientX - cx - origin.x) / origin.scale;
			const fy = (clientY - cy - origin.y) / origin.scale;
			commit({ scale, x: clientX - cx - fx * scale, y: clientY - cy - fy * scale }, movingNow);
		}

		function onStart(event) {
			if (event.touches.length === 2) {
				event.preventDefault();
				const [a, b] = event.touches;
				const midX = (a.clientX + b.clientX) / 2;
				const midY = (a.clientY + b.clientY) / 2;
				const origin = viewRef.current;
				const { cx, cy } = center();
				gesture.type = "pinch";
				gesture.dist = distance(a, b) || 1;
				gesture.origin = origin;
				gesture.imageX = (midX - cx - origin.x) / origin.scale;
				gesture.imageY = (midY - cy - origin.y) / origin.scale;
				setMoving(true);
				return;
			}
			if (event.touches.length !== 1) return;
			const t = event.touches[0];
			const now = Date.now();
			const again =
				now - tap.t < 280 && Math.hypot(t.clientX - tap.x, t.clientY - tap.y) < 28;
			tap.t = now;
			tap.x = t.clientX;
			tap.y = t.clientY;
			if (again) {
				event.preventDefault();
				gesture.type = "";
				if (viewRef.current.scale > 1) commit({ scale: 1, x: 0, y: 0 }, false);
				else zoomAt(t.clientX, t.clientY, 2.5, false);
				return;
			}
			if (viewRef.current.scale > 1) {
				gesture.type = "pan";
				gesture.panX = t.clientX;
				gesture.panY = t.clientY;
				gesture.origin = viewRef.current;
				setMoving(true);
			}
		}

		function onMove(event) {
			if (gesture.type === "pinch" && event.touches.length === 2) {
				event.preventDefault();
				const [a, b] = event.touches;
				const midX = (a.clientX + b.clientX) / 2;
				const midY = (a.clientY + b.clientY) / 2;
				const { cx, cy } = center();
				const scale = clamp(gesture.origin.scale * (distance(a, b) / gesture.dist), MIN, MAX);
				commit(
					{
						scale,
						x: midX - cx - gesture.imageX * scale,
						y: midY - cy - gesture.imageY * scale,
					},
					true,
				);
				return;
			}
			if (gesture.type === "pan" && event.touches.length === 1) {
				event.preventDefault();
				const t = event.touches[0];
				commit(
					{
						scale: gesture.origin.scale,
						x: gesture.origin.x + (t.clientX - gesture.panX),
						y: gesture.origin.y + (t.clientY - gesture.panY),
					},
					true,
				);
			}
		}

		function onEnd(event) {
			if (event.touches.length > 0) return;
			gesture.type = "";
			setMoving(false);
			const current = viewRef.current;
			if (current.scale <= 1.02) commit({ scale: 1, x: 0, y: 0 }, false);
		}

		function onWheel(event) {
			event.preventDefault();
			const factor = event.deltaY < 0 ? 1.12 : 1 / 1.12;
			zoomAt(event.clientX, event.clientY, viewRef.current.scale * factor, false);
		}

		el.addEventListener("touchstart", onStart, { passive: false });
		el.addEventListener("touchmove", onMove, { passive: false });
		el.addEventListener("touchend", onEnd);
		el.addEventListener("touchcancel", onEnd);
		el.addEventListener("wheel", onWheel, { passive: false });
		return () => {
			el.removeEventListener("touchstart", onStart);
			el.removeEventListener("touchmove", onMove);
			el.removeEventListener("touchend", onEnd);
			el.removeEventListener("touchcancel", onEnd);
			el.removeEventListener("wheel", onWheel);
		};
	}, [src]);

	const zoomed = view.scale > 1;

	return (
		<div
			ref={stageRef}
			className={zoomed ? "zoom-photo is-zoomed" : "zoom-photo"}
			data-scale={view.scale.toFixed(2)}
		>
			<img
				src={src}
				alt={alt}
				draggable={false}
				style={{
					transform: `translate(${view.x}px, ${view.y}px) scale(${view.scale})`,
					transition: moving ? "none" : "transform 0.18s ease",
				}}
			/>
		</div>
	);
}
