const HANDED_KEY = "antrasha_handed_photo_ids";

export function readHandedIds() {
	try {
		const raw = JSON.parse(localStorage.getItem(HANDED_KEY) || "[]");
		return new Set(Array.isArray(raw) ? raw.filter(Boolean) : []);
	} catch {
		return new Set();
	}
}

export function rememberHandedIds(ids) {
	const next = readHandedIds();
	for (const id of ids) {
		if (id) next.add(id);
	}
	localStorage.setItem(HANDED_KEY, JSON.stringify([...next]));
	return next;
}
