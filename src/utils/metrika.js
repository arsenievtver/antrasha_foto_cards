export const METRIKA_COUNTER_ID = 87582816;

export function reachMetrikaGoal(goal) {
	if (typeof window === "undefined" || typeof window.ym !== "function") return;
	window.ym(METRIKA_COUNTER_ID, "reachGoal", goal);
}
