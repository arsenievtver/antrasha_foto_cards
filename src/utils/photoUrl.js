/** Уменьшенная копия в том же бакете: grid/<путь>.webp. Оригинал остаётся для открытой вещи. */
export function gridPhotoUrl(url) {
	if (!url || !url.includes("storage.yandexcloud.net/")) return url || "";
	try {
		const parsed = new URL(url);
		const parts = parsed.pathname.split("/").filter(Boolean);
		if (parts.length < 2) return url;
		const bucket = parts[0];
		const key = parts
			.slice(1)
			.map((part) => decodeURIComponent(part))
			.join("/");
		if (key.startsWith("grid/") || key.includes("/grid/")) return url;
		const dot = key.lastIndexOf(".");
		const stem = dot > 0 ? key.slice(0, dot) : key;
		const gridKey = `grid/${stem}.webp`;
		const encoded = gridKey.split("/").map((part) => encodeURIComponent(part)).join("/");
		return `${parsed.origin}/${bucket}/${encoded}`;
	} catch {
		return url;
	}
}
