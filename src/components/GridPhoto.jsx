import { useEffect, useState } from "react";
import { gridPhotoUrl } from "../utils/photoUrl";

/** Сетка берёт уменьшенную копию. Если её нет — один раз полный кадр. */
export default function GridPhoto({ url, alt, eager = false }) {
	const [src, setSrc] = useState(() => gridPhotoUrl(url));

	useEffect(() => {
		setSrc(gridPhotoUrl(url));
	}, [url]);

	return (
		<img
			src={src}
			alt={alt}
			loading={eager ? "eager" : "lazy"}
			decoding="async"
			fetchPriority={eager ? "high" : "auto"}
			onError={() => setSrc((current) => (current === url ? current : url))}
		/>
	);
}
