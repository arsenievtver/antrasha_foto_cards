export function photoBrand(photo) {
	if (typeof photo?.brand === "string" && photo.brand.trim()) return photo.brand.trim();
	const tag = (photo?.tags || []).find((t) => t.type === "brand" && t.name);
	return tag?.name?.trim() || "";
}

export function photoKind(photo) {
	if (typeof photo?.card_caption === "string" && photo.card_caption.trim()) {
		return photo.card_caption.trim();
	}
	if (typeof photo?.product_type === "string" && photo.product_type.trim()) {
		return photo.product_type.trim();
	}
	const tag = (photo?.tags || []).find((t) => t.type === "product_type" && t.name);
	return tag?.name?.trim() || "";
}
