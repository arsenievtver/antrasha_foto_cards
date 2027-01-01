/** Чистая логика экрана «Магазин»: границы периодов и выбор более свежего ответа. */

export const BROWSABLE = new Set(["day", "week", "month", "season", "year"]);

export function parseDay(iso) {
  return new Date(`${iso}T00:00:00`);
}

export function isoDay(d) {
  const m = String(d.getMonth() + 1).padStart(2, "0");
  const day = String(d.getDate()).padStart(2, "0");
  return `${d.getFullYear()}-${m}-${day}`;
}

export function periodBounds(period, iso) {
  const d = parseDay(iso);
  if (period === "month") {
    return {
      from: isoDay(new Date(d.getFullYear(), d.getMonth(), 1)),
      to: isoDay(new Date(d.getFullYear(), d.getMonth() + 1, 0)),
    };
  }
  if (period === "week") {
    const monday = new Date(d.getFullYear(), d.getMonth(), d.getDate() - ((d.getDay() + 6) % 7));
    return {
      from: isoDay(monday),
      to: isoDay(new Date(monday.getFullYear(), monday.getMonth(), monday.getDate() + 6)),
    };
  }
  if (period === "season") {
    const year = d.getFullYear();
    const month = d.getMonth() + 1;
    if (month >= 8) return { from: `${year}-08-01`, to: `${year + 1}-01-31` };
    if (month === 1) return { from: `${year - 1}-08-01`, to: `${year}-01-31` };
    return { from: `${year}-02-01`, to: `${year}-07-31` };
  }
  if (period === "year") {
    const year = d.getFullYear();
    return { from: `${year}-01-01`, to: `${year}-12-31` };
  }
  return { from: iso, to: iso };
}

/** Прошлый период, в который попадает дата on. null — нужен текущий. */
export function pastPeriod(period, on, current) {
  if (!on || !current || !BROWSABLE.has(period)) return null;
  const { from, to } = periodBounds(period, on < current.history_from ? current.history_from : on);
  if (from >= current.from) return null;
  return { from, to, today: current.today, history_from: current.history_from, past: true };
}

/** Ответ, снятый раньше уже показанного, экран не меняет, в каком бы порядке ответы ни пришли. */
export function nextBoard(current, incoming) {
  if (!incoming) return current;
  if (!current?.periods) return incoming;
  if (!incoming.periods) {
    return { ...current, status: incoming.status, error: incoming.error };
  }
  const prev = Date.parse(current.generated_at);
  const next = Date.parse(incoming.generated_at);
  if (Number.isFinite(prev) && Number.isFinite(next) && next < prev) return current;
  return incoming;
}
