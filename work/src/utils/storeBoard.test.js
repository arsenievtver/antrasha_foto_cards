import assert from "node:assert/strict";
import { test } from "node:test";
import { nextBoard, pastPeriod, periodBounds } from "./storeBoard.js";

const week = { from: "2026-12-28", today: "2027-01-01", history_from: "2024-01-01" };
const at = (time, extra = {}) => ({
  status: "ready",
  error: null,
  generated_at: `2026-12-30T${time}+00:00`,
  periods: {},
  ...extra,
});

test("границы недели и месяца", () => {
  assert.deepEqual(periodBounds("week", "2027-01-01"), { from: "2026-12-28", to: "2027-01-03" });
  assert.deepEqual(periodBounds("week", "2026-11-15"), { from: "2026-11-09", to: "2026-11-15" });
  assert.deepEqual(periodBounds("month", "2028-02-10"), { from: "2028-02-01", to: "2028-02-29" });
});

test("границы сезона и года", () => {
  assert.deepEqual(periodBounds("season", "2026-12-28"), { from: "2026-08-01", to: "2027-01-31" });
  assert.deepEqual(periodBounds("season", "2026-01-10"), { from: "2025-08-01", to: "2026-01-31" });
  assert.deepEqual(periodBounds("season", "2026-03-10"), { from: "2026-02-01", to: "2026-07-31" });
  assert.deepEqual(periodBounds("year", "2026-12-28"), { from: "2026-01-01", to: "2026-12-31" });
});

test("дата внутри текущего периода прошлым не считается", () => {
  assert.equal(pastPeriod("week", "2026-12-29", week), null);
  assert.equal(pastPeriod("week", "2026-12-27", week).from, "2026-12-21");
  assert.equal(pastPeriod("season", "2026-09-01", { from: "2026-08-01", today: "2026-12-28", history_from: "2024-01-01" }), null);
  assert.equal(pastPeriod("season", "2026-03-01", { from: "2026-08-01", today: "2026-12-28", history_from: "2024-01-01" }).from, "2026-02-01");
  assert.equal(pastPeriod("year", "2025-06-01", { from: "2026-01-01", today: "2026-12-28", history_from: "2024-01-01" }).from, "2025-01-01");
  assert.equal(pastPeriod("day", "2020-05-05", week).from, "2024-01-01");
});

test("запоздавший старый ответ не заменяет новый", () => {
  const fresh = at("11:30:00.5");
  assert.equal(nextBoard(fresh, at("11:20:00")), fresh);
  assert.equal(nextBoard(fresh, at("11:40:00")).generated_at, "2026-12-30T11:40:00+00:00");
});

test("ответ без данных меняет только состояние", () => {
  const fresh = at("11:30:00");
  assert.deepEqual(nextBoard(fresh, { status: "running", error: "сбой", generated_at: null, periods: null }), {
    ...fresh,
    status: "running",
    error: "сбой",
  });
});
