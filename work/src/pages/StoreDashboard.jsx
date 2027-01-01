import { memo, useCallback, useEffect, useRef, useState } from "react";
import { fetchStoreBoard, fetchStorePeriod, refreshStoreDashboard } from "../api.js";
import { num } from "../utils/money.js";
import { BROWSABLE, isoDay, nextBoard, parseDay, pastPeriod } from "../utils/storeBoard.js";

const PERIODS = [
  { id: "day", label: "День" },
  { id: "week", label: "Неделя" },
  { id: "month", label: "Месяц" },
  { id: "season", label: "Сезон" },
  { id: "year", label: "Год" },
];

function rub(value) {
  if (value === null || value === undefined || value === "") return "—";
  const n = num(value);
  if (Math.abs(n) >= 1_000_000) {
    return `${(n / 1_000_000).toLocaleString("ru-RU", { maximumFractionDigits: 2 })} млн`;
  }
  if (Math.abs(n) >= 10_000) {
    return `${Math.round(n).toLocaleString("ru-RU")} ₽`;
  }
  return `${n.toLocaleString("ru-RU", { maximumFractionDigits: 0 })} ₽`;
}

function nOrDash(value, digits = 0) {
  if (value === null || value === undefined || value === "") return "—";
  return num(value).toLocaleString("ru-RU", { maximumFractionDigits: digits });
}

function share(value) {
  return value == null ? "—" : `${nOrDash(value, 1)}%`;
}

function funnelValue(row, field) {
  const value = row[field];
  if (row.key === "avg_item" || row.key === "avg_check" || row.key === "median_check") return rub(value);
  if (row.key === "conversion") return `${nOrDash(value, 1)}%`;
  return nOrDash(value, row.key === "units_per_check" ? 2 : 0);
}

function pct(value) {
  if (value === null || value === undefined || value === "") return "—";
  const n = num(value);
  const sign = n > 0 ? "+" : "";
  return `${sign}${n.toLocaleString("ru-RU", { maximumFractionDigits: 1 })}%`;
}

function pctShort(value) {
  if (value === null || value === undefined || value === "") return "—";
  const n = Math.round(num(value));
  const sign = n > 0 ? "+" : "";
  return `${sign}${n}%`;
}

function toneClass(delta, invert = false) {
  if (delta === null || delta === undefined) return "";
  const n = num(delta);
  const bad = invert ? n > 4 : n < -4;
  const good = invert ? n < -4 : n > 4;
  if (bad) return "sd-delta--bad";
  if (good) return "sd-delta--good";
  return "";
}

function whenLabel(iso) {
  if (!iso) return "";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return "";
  return d.toLocaleString("ru-RU", { day: "2-digit", month: "2-digit", hour: "2-digit", minute: "2-digit" });
}

function axisRub(value) {
  const n = num(value);
  if (Math.abs(n) >= 1_000_000) {
    return `${(n / 1_000_000).toLocaleString("ru-RU", { maximumFractionDigits: 1 })} млн`;
  }
  if (Math.abs(n) >= 1000) {
    return `${Math.round(n / 1000).toLocaleString("ru-RU")} тыс`;
  }
  return `${Math.round(n)}`;
}

function axisPlain(value, yMax) {
  const n = num(value);
  if (Math.abs(num(yMax)) >= 1000) return Math.round(n / 1000).toLocaleString("ru-RU");
  return `${Math.round(n)}`;
}

function barValue(value) {
  const n = num(value);
  if (!n) return "0";
  if (Math.abs(n) >= 1_000_000) {
    return `${(n / 1_000_000).toLocaleString("ru-RU", { maximumFractionDigits: 2 })} млн`;
  }
  if (Math.abs(n) >= 10_000) {
    return `${Math.round(n / 1000).toLocaleString("ru-RU")} тыс`;
  }
  return Math.round(n).toLocaleString("ru-RU");
}

function overlayValue(value, yMax) {
  const n = num(value);
  const max = Math.abs(num(yMax));
  if (max >= 10_000 && max < 1_000_000 && Math.abs(n) >= 1000) {
    return Math.round(n / 1000).toLocaleString("ru-RU");
  }
  return axisRub(value);
}

function yearOverlayValue(value) {
  const n = num(value);
  if (!n) return "0";
  return (n / 1_000_000).toLocaleString("ru-RU", { maximumFractionDigits: 1 });
}

function overlayTone(delta) {
  if (delta === null || delta === undefined) return "is-base";
  const n = num(delta);
  if (n > 0.4) return "is-up";
  if (n < -0.4) return "is-down";
  return "is-flat";
}

function seriesPoints(values, max) {
  const n = values.length;
  if (n < 1) return "";
  return values
    .map((value, i) => {
      const x = ((i + 0.5) / n) * 100;
      const y = 100 - Math.min(100, Math.max(0, (num(value) / max) * 100));
      return `${x.toFixed(2)},${y.toFixed(2)}`;
    })
    .join(" ");
}

function shiftDay(period, iso, step) {
  const d = parseDay(iso);
  if (period === "month") return isoDay(new Date(d.getFullYear(), d.getMonth() + step, 1));
  if (period === "year") return `${d.getFullYear() + step}-01-01`;
  if (period === "season") {
    const month = d.getMonth() + 1;
    if (step < 0) return month >= 8 ? `${d.getFullYear()}-02-01` : `${d.getFullYear() - 1}-08-01`;
    return month >= 8 ? `${d.getFullYear() + 1}-02-01` : `${d.getFullYear()}-08-01`;
  }
  d.setDate(d.getDate() + step * (period === "week" ? 7 : 1));
  return isoDay(d);
}

function shortDay(iso, withYear = false) {
  return parseDay(iso).toLocaleDateString("ru-RU", {
    day: "numeric",
    month: "short",
    ...(withYear ? { year: "numeric" } : {}),
  });
}

function periodTitle(period, from, to) {
  const d = parseDay(from);
  if (period === "month") return d.toLocaleDateString("ru-RU", { month: "long", year: "numeric" });
  if (period === "day") {
    return d.toLocaleDateString("ru-RU", { weekday: "short", day: "numeric", month: "long", year: "numeric" });
  }
  if (period === "year") return String(d.getFullYear());
  if (period === "season") {
    const year = d.getFullYear();
    return d.getMonth() >= 7 ? `осень–зима ${year}/${String(year + 1).slice(2)}` : `весна–лето ${year}`;
  }
  return `${shortDay(from)} — ${shortDay(to, true)}`;
}

function NavArrow({ dir }) {
  return (
    <svg viewBox="0 0 18 34" aria-hidden="true">
      <path d={dir < 0 ? "M16 2 2 17l14 15" : "M2 2l14 15L2 32"} />
    </svg>
  );
}

function PeriodNav({ period, data, onPick }) {
  const prev = shiftDay(period, data.from, -1);
  const next = shiftDay(period, data.from, 1);
  const canPrev = prev >= data.history_from;
  const isMonth = period === "month";
  return (
    <div className="sd-nav">
      <button type="button" aria-label="Предыдущий период" disabled={!canPrev} onClick={() => onPick(prev)}>
        <NavArrow dir={-1} />
      </button>
      <label className="sd-nav__pick">
        <span>{periodTitle(period, data.from, data.to)}</span>
        <input
          type={isMonth ? "month" : "date"}
          aria-label="Выбрать дату"
          value={isMonth ? data.from.slice(0, 7) : data.from}
          min={isMonth ? data.history_from.slice(0, 7) : data.history_from}
          max={isMonth ? data.today.slice(0, 7) : data.today}
          onClick={(e) => {
            try {
              e.currentTarget.showPicker?.();
            } catch {
              /* браузер откроет выбор сам */
            }
          }}
          onChange={(e) => {
            const v = e.target.value;
            if (v) onPick(isMonth ? `${v}-01` : v);
          }}
        />
      </label>
      <button type="button" aria-label="Следующий период" disabled={!data.past} onClick={() => onPick(next)}>
        <NavArrow dir={1} />
      </button>
    </div>
  );
}

function RevenueChart({ chart, onPickDay }) {
  const labels = chart?.labels || [];
  const current = chart?.current || [];
  const max = Math.max(1, num(chart?.y_max) || Math.max(1, ...current));
  if (!labels.length || chart?.kind === "none") return null;
  const avg = chart?.average;
  const kind = chart?.kind || "line";
  const overlays = chart?.overlays || [];
  const asLine = kind === "overlay";
  const compactOverlays = overlays.length > 6;
  const plainAxis = kind === "labeled" || kind === "line";
  const traffic = chart?.traffic || [];
  const trafficMax = Math.max(1, num(chart?.traffic_y_max) || 1);
  const hasTraffic = traffic.some((value) => value != null);
  return (
    <div className={`sd-chart sd-chart--${kind}${compactOverlays ? " sd-chart--year" : ""}${hasTraffic ? " sd-chart--dual" : ""}`} aria-label="Выручка">
      {chart.caption ? <p className="sd-chart__caption">{chart.caption}</p> : null}
      <div className="sd-chart__frame">
        <div className="sd-chart__y" aria-hidden>
          {[...(chart.y_ticks || [])].reverse().map((tick, i) => (
            <span key={`y-${i}`}>{plainAxis ? axisPlain(tick, chart.y_max) : axisRub(tick)}</span>
          ))}
        </div>
        <div className="sd-chart__main">
          <div className="sd-chart__plot">
            <div className="sd-chart__canvas">
            {(chart.y_ticks || []).map((tick, i) => (
              <i
                key={`g-${i}`}
                className="sd-chart__grid"
                style={{ bottom: `${(num(tick) / max) * 100}%` }}
              />
            ))}
            {avg != null ? (
              <div className="sd-chart__avg" style={{ bottom: `${Math.min(100, (num(avg) / max) * 100)}%` }}>
                <span>ср. {axisRub(avg)}</span>
              </div>
            ) : null}
            {asLine ? (
              <svg className="sd-chart__line" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden>
                <polyline points={seriesPoints(current, max)} />
              </svg>
            ) : null}
            {hasTraffic ? (
              <svg className="sd-chart__line sd-chart__line--traffic" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden>
                {chartSegments(traffic, trafficMax).map((points) => {
                  const d = smoothPath(points);
                  return d ? <path key={d} d={d} /> : null;
                })}
              </svg>
            ) : null}
            {hasTraffic
              ? traffic.map((value, i) =>
                  value == null || traffic.filter((item) => item != null).length > 1 ? null : (
                    <i
                      key={`tv-${i}`}
                      className="sd-chart__dot sd-chart__dot--overlay"
                      style={{
                        left: `${((i + 0.5) / traffic.length) * 100}%`,
                        bottom: `${Math.min(100, Math.max(0, (num(value) / trafficMax) * 100))}%`,
                      }}
                    />
                  ),
                )
              : null}
            {overlays.map((ov) => {
              const left = (ov.from / labels.length) * 100;
              const width = ((ov.to - ov.from + 1) / labels.length) * 100;
              const level = ov.level ?? ov.value;
              const bottom = Math.min(100, (num(level) / max) * 100);
              return (
                <div
                  key={`${ov.label}-${ov.from}`}
                  className={`sd-chart__ov ${overlayTone(ov.delta_pct)}`}
                  style={{ left: `${left}%`, width: `${width}%`, bottom: `${bottom}%` }}
                >
                  <b>{compactOverlays ? yearOverlayValue(ov.value) : overlayValue(ov.value, max)}</b>
                  <i />
                  {ov.delta_pct != null ? <em>{compactOverlays ? pctShort(ov.delta_pct) : pct(ov.delta_pct)}</em> : null}
                </div>
              );
            })}
            {asLine ? null : (
            <div className={`sd-chart__cols${chart.show_values ? " is-labeled" : ""}`}>
              {labels.map((label, i) => {
                const raw = (num(current[i]) / max) * 100;
                const peak = num(current[i]) > max;
                const h = Math.max(current[i] ? 2 : 0, Math.min(100, Math.round(raw)));
                const today = chart.today_index === i;
                return (
                  <div
                    key={`${label}-${i}`}
                    className={`sd-chart__col${today ? " is-today" : ""}${peak ? " is-peak" : ""}${onPickDay ? " is-pickable" : ""}`}
                    role={onPickDay ? "button" : undefined}
                    tabIndex={onPickDay ? 0 : undefined}
                    aria-label={onPickDay ? `${shortDay(chart.days[i])}: ${rub(current[i])}` : undefined}
                    onClick={onPickDay ? () => onPickDay(chart.days[i]) : undefined}
                    onKeyDown={onPickDay ? (e) => e.key === "Enter" && onPickDay(chart.days[i]) : undefined}
                  >
                    <div className="sd-chart__stack" style={{ height: `${h}%` }}>
                      {chart.show_values ? <span className="sd-chart__val">{barValue(current[i])}</span> : null}
                      <div className="sd-chart__bar sd-chart__bar--cur" />
                    </div>
                  </div>
                );
              })}
            </div>
            )}
            </div>
          </div>
          <div className={`sd-chart__x${chart.show_values ? " is-labeled" : ""}`}>
            {labels.map((label, i) => (
              <span key={`x-${i}`}>
                {chart.ticks?.[i] ? (
                  <>
                    {label}
                    {chart.sublabels?.[i] ? <small>{chart.sublabels[i]}</small> : null}
                  </>
                ) : null}
              </span>
            ))}
          </div>
        </div>
        {hasTraffic ? (
          <div className="sd-chart__y sd-chart__y--traffic" aria-hidden>
            {[...(chart.traffic_y_ticks || [])].reverse().map((tick, i) => (
              <span key={`t-${i}`}>{nOrDash(tick)}</span>
            ))}
          </div>
        ) : null}
      </div>
      {(chart.peaks || []).length ? (
        <p className="sd-chart__note">
          Выше шкалы:{" "}
          {chart.peaks
            .map((p) => {
              const d = new Date(`${p.day}T00:00:00`);
              const when = Number.isNaN(d.getTime())
                ? p.day
                : d.toLocaleDateString("ru-RU", { day: "numeric", month: "short" });
              return `${when} — ${barValue(p.value)}`;
            })
            .join(", ")}
        </p>
      ) : null}
      {chart.note && kind !== "labeled" ? <p className="sd-chart__note">{chart.note}</p> : null}
    </div>
  );
}

function chartSegments(values, max) {
  const n = values.length;
  const segments = [];
  let current = [];
  values.forEach((value, i) => {
    if (value == null) {
      if (current.length) segments.push(current);
      current = [];
      return;
    }
    current.push({
      x: ((i + 0.5) / n) * 100,
      y: 100 - Math.min(100, Math.max(0, (num(value) / max) * 100)),
    });
  });
  if (current.length) segments.push(current);
  return segments;
}

function smoothPath(points) {
  if (points.length < 2) return "";
  if (points.length === 2) {
    return `M ${points[0].x.toFixed(2)} ${points[0].y.toFixed(2)} L ${points[1].x.toFixed(2)} ${points[1].y.toFixed(2)}`;
  }
  const n = points.length;
  const dx = [];
  const slope = [];
  for (let i = 0; i < n - 1; i += 1) {
    dx[i] = points[i + 1].x - points[i].x;
    slope[i] = dx[i] ? (points[i + 1].y - points[i].y) / dx[i] : 0;
  }
  const tangent = new Array(n);
  tangent[0] = slope[0];
  tangent[n - 1] = slope[n - 2];
  for (let i = 1; i < n - 1; i += 1) {
    tangent[i] = slope[i - 1] * slope[i] <= 0 ? 0 : (slope[i - 1] + slope[i]) / 2;
  }
  for (let i = 0; i < n - 1; i += 1) {
    if (!slope[i]) {
      tangent[i] = 0;
      tangent[i + 1] = 0;
      continue;
    }
    const a = tangent[i] / slope[i];
    const b = tangent[i + 1] / slope[i];
    const sum = a * a + b * b;
    if (sum > 9) {
      const scale = 3 / Math.sqrt(sum);
      tangent[i] = scale * a * slope[i];
      tangent[i + 1] = scale * b * slope[i];
    }
  }
  let d = `M ${points[0].x.toFixed(2)} ${points[0].y.toFixed(2)}`;
  for (let i = 0; i < n - 1; i += 1) {
    const c1x = points[i].x + dx[i] / 3;
    const c1y = points[i].y + (tangent[i] * dx[i]) / 3;
    const c2x = points[i + 1].x - dx[i] / 3;
    const c2y = points[i + 1].y - (tangent[i + 1] * dx[i]) / 3;
    d += ` C ${c1x.toFixed(2)} ${c1y.toFixed(2)}, ${c2x.toFixed(2)} ${c2y.toFixed(2)}, ${points[i + 1].x.toFixed(2)} ${points[i + 1].y.toFixed(2)}`;
  }
  return d;
}

function TrafficChart({ chart }) {
  const labels = chart?.labels || [];
  const current = chart?.current || [];
  const max = Math.max(1, num(chart?.y_max) || 1);
  if (!labels.length || chart?.kind !== "traffic") return null;
  return (
    <div className="sd-chart sd-chart--traffic" aria-label="Трафик">
      {chart.caption ? <p className="sd-chart__caption">{chart.caption}</p> : null}
      <div className="sd-chart__frame">
        <div className="sd-chart__y" aria-hidden>
          {[...(chart.y_ticks || [])].reverse().map((tick, i) => (
            <span key={`ty-${i}`}>{nOrDash(tick)}</span>
          ))}
        </div>
        <div className="sd-chart__main">
          <div className="sd-chart__plot">
            <div className="sd-chart__canvas">
              {(chart.y_ticks || []).map((tick, i) => (
                <i key={`g-${i}`} className="sd-chart__grid" style={{ bottom: `${(num(tick) / max) * 100}%` }} />
              ))}
              <svg className="sd-chart__line" viewBox="0 0 100 100" preserveAspectRatio="none" aria-hidden>
                {chartSegments(current, max).map((points) => {
                  const d = smoothPath(points);
                  return d ? <path key={d} d={d} /> : null;
                })}
              </svg>
              {current.length <= 40
                ? current.map((value, i) =>
                    value == null ? null : (
                      <i
                        key={`dot-${i}`}
                        className="sd-chart__dot"
                        style={{
                          left: `${((i + 0.5) / current.length) * 100}%`,
                          bottom: `${Math.min(100, Math.max(0, (num(value) / max) * 100))}%`,
                        }}
                      />
                    ),
                  )
                : null}
            </div>
          </div>
          <div className="sd-chart__x">
            {labels.map((label, i) => (
              <span key={`x-${i}`}>
                {chart.ticks?.[i] ? (
                  <>
                    {label}
                    {chart.sublabels?.[i] ? <small>{chart.sublabels[i]}</small> : null}
                  </>
                ) : null}
              </span>
            ))}
          </div>
        </div>
      </div>
    </div>
  );
}

function TrafficBlock({ block, compare }) {
  if (!block) return null;
  if (!block.ready) {
    return (
      <section className="dash-card">
        <h3 className="dash-card__title">Трафик</h3>
        <p className="sd-chart__note">Нет данных счётчика</p>
      </section>
    );
  }
  const men = block.men;
  const women = block.women;
  return (
    <section className="dash-card">
      <h3 className="dash-card__title">Трафик</h3>
      {block.hint ? <p className="sd-chart__caption">{block.hint}</p> : null}
      <TrafficChart chart={block.chart} />
      {men != null && women != null ? (
        <div className="sd-gender">
          <div className="sd-gender__bar" aria-hidden>
            <span className="sd-gender__men" style={{ width: `${men}%` }} />
            <span className="sd-gender__women" style={{ width: `${women}%` }} />
          </div>
          <div className="sd-gender__legend">
            <span>Мужчины {nOrDash(men, 1)}%</span>
            <span>Женщины {nOrDash(women, 1)}%</span>
          </div>
        </div>
      ) : null}
      <div className="sd-kpis sd-kpis--traffic">
        <div>
          <strong>{nOrDash(block.visitors)}</strong>
          {compare && block.visitors_delta != null ? <span className={toneClass(block.visitors_delta)}>{pct(block.visitors_delta)}</span> : null}
          <small>вошедшие</small>
        </div>
        <div>
          <strong>{block.stay != null ? `${nOrDash(block.stay)} мин` : "—"}</strong>
          {compare && block.stay_delta != null ? <span className={toneClass(block.stay_delta)}>{pct(block.stay_delta)}</span> : null}
          <small>в бутике</small>
        </div>
        <div>
          <strong>{block.per_visitor != null ? rub(block.per_visitor) : "—"}</strong>
          {compare && block.per_visitor_delta != null ? <span className={toneClass(block.per_visitor_delta)}>{pct(block.per_visitor_delta)}</span> : null}
          <small>с посетителя</small>
        </div>
      </div>
    </section>
  );
}

function StatusBar({ aStatus }) {
  const order = [
    ["в ритме", "sd-seg--ok"],
    ["просрочил визит", "sd-seg--warn"],
    ["покупает меньше", "sd-seg--mid"],
    ["ушёл (>12 мес)", "sd-seg--bad"],
    ["одна покупка", "sd-seg--mute"],
  ];
  const items = order
    .map(([key, cls]) => ({ key, cls, n: num(aStatus?.[key]?.clients) }))
    .filter((x) => x.n > 0);
  const total = items.reduce((s, x) => s + x.n, 0);
  if (!total) return null;
  return (
    <div className="sd-status">
      <div className="sd-status__bar">
        {items.map((x) => (
          <span key={x.key} className={x.cls} style={{ width: `${(x.n / total) * 100}%` }} title={`${x.key}: ${x.n}`} />
        ))}
      </div>
      <ul className="sd-status__legend">
        {items.map((x) => (
          <li key={x.key}>
            {x.key}: {x.n}
          </li>
        ))}
      </ul>
    </div>
  );
}


function daysLabel(value) {
  if (value === null || value === undefined || value === "") return "—";
  const n = Math.round(num(value));
  const mod10 = n % 10;
  const mod100 = n % 100;
  const word = mod10 === 1 && mod100 !== 11 ? "день" : mod10 >= 2 && mod10 <= 4 && (mod100 < 12 || mod100 > 14) ? "дня" : "дней";
  return `${n} ${word}`;
}

const IntakeBlock = memo(function IntakeBlock({ intakes }) {
  const [open, setOpen] = useState("");
  const brands = intakes?.brands || [];
  return (
    <section className="dash-card">
      <h3 className="dash-card__title">Продажи поставок сезона</h3>
      {!brands.length ? (
        <p className="field-hint">
          Цифры появятся, как только соберутся продажи оприходований с начала сезона — по маркам и поставкам.
        </p>
      ) : (
        <>
      <div className="sd-kpis">
        <div>
          <strong>{share(intakes.sold_pct)}</strong>
          <span>продано</span>
          <small>
            {nOrDash(intakes.sold)} из {nOrDash(intakes.available ?? intakes.arrived)} шт
          </small>
        </div>
        <div>
          <strong>{nOrDash(intakes.left)}</strong>
          <span>ещё в наличии, шт</span>
          <small>{rub(intakes.left_cost)}</small>
        </div>
        <div>
          <strong>{daysLabel(intakes.days)}</strong>
          <span>старшей поставке</span>
          <small>
            {nOrDash(intakes.shipments)} поставок
            {intakes.written_off ? ` · списано ${nOrDash(intakes.written_off)}` : ""}
          </small>
        </div>
      </div>
      <ul className="sd-intakes">
        <li className="sd-intakes__head" aria-hidden>
          <span>марка</span>
          <strong>%</strong>
          <em>осталось</em>
          <small>продано</small>
        </li>
        {brands.map((brand) => {
          const expanded = open === brand.brand;
          return (
            <li key={brand.brand} className={brand.slow ? "is-slow" : ""}>
              <button type="button" className="sd-intakes__brand" onClick={() => setOpen(expanded ? "" : brand.brand)}>
                <span>
                  {brand.brand}
                  <small>
                    {daysLabel(brand.days)}
                    {brand.last_days != null && brand.last_days !== brand.days
                      ? ` · последняя поставка ${daysLabel(brand.last_days)} назад`
                      : ""}
                    {brand.weeks_cover != null ? ` · запас на ${nOrDash(brand.weeks_cover, 1)} нед` : ""}
                  </small>
                </span>
                <strong>{share(brand.sold_pct)}</strong>
                <em>
                  {nOrDash(brand.left)}
                  <small>из {nOrDash(brand.available ?? brand.arrived)}</small>
                </em>
                <small>{nOrDash(brand.sold)} шт</small>
              </button>
              {expanded
                ? brand.shipments.map((ship) => (
                    <div key={ship.id || `${ship.day}-${ship.name}`} className={`sd-intakes__ship${ship.slow ? " is-slow" : ""}`}>
                      <span>
                        {shortDay(ship.day)} · {ship.name}
                        <small>
                          {daysLabel(ship.days)}
                          {ship.written_off ? ` · списано ${nOrDash(ship.written_off)}` : ""}
                          {ship.weeks_cover != null ? ` · запас на ${nOrDash(ship.weeks_cover, 1)} нед` : ""}
                        </small>
                      </span>
                      <strong>{share(ship.sold_pct)}</strong>
                      <em>
                        {nOrDash(ship.left)}
                        <small>из {nOrDash(ship.available ?? ship.arrived)}</small>
                      </em>
                      <small>{nOrDash(ship.sold)} шт</small>
                    </div>
                  ))
                : null}
            </li>
          );
        })}
      </ul>
      <p className="field-hint">
        С {shortDay(intakes.season_from)} по оприходованиям сезона. В знаменателе — поставки сезона и остаток тех же карточек на начало. Продано — этот запас минус то, что ещё лежит, и списания. Если остаток переложили на новые карточки, это не новая поставка.
        Нажмите марку, чтобы увидеть поставки. Медленные — больше 45 дней и меньше 40% продаж.
      </p>
        </>
      )}
    </section>
  );
});

const StoreBody = memo(function StoreBody({ data, profitPending, onPickDay }) {
  const cur = data.current || {};
  const base = data.base || {};
  const profit = data.profit || {};
  const profitBase = data.profit_base || {};
  const clients = data.clients || {};
  const weekly = clients.weekly || {};
  const stock = data.stock || {};
  const compare = Boolean(data.compare);
  const past = Boolean(data.past);
  const shown = data.period;
  const listMod = compare ? "" : " is-plain";

  return (
    <div className="sd-body">
      {data.diagnosis ? (
        <section className={`sd-diag sd-diag--${data.diagnosis.tone || "neutral"}`}>
          <h2>{data.diagnosis.title}</h2>
          <p>{data.diagnosis.text}</p>
        </section>
      ) : null}

      <section className="dash-card">
        <h3 className="dash-card__title">Выручка бутика</h3>
        {shown === "day" ? (
          <div className="sd-kpis sd-kpis--day">
            <div>
              <strong>{rub(cur.revenue)}</strong>
            </div>
          </div>
        ) : (
          <div className="sd-kpis">
            <div>
              <strong>{rub(cur.revenue)}</strong>
              {compare ? <span className={toneClass(data.delta_pct?.revenue)}>{pct(data.delta_pct?.revenue)}</span> : null}
              <small>
                {compare ? (
                  <>
                    год назад
                    <br />
                    {rub(base.revenue)}
                  </>
                ) : (
                  "выручка"
                )}
              </small>
            </div>
            <div>
              <strong>{nOrDash(cur.checks)}</strong>
              {compare ? <span className={toneClass(data.delta_pct?.checks)}>{pct(data.delta_pct?.checks)}</span> : null}
              <small>
                чеков
                {compare ? (
                  <>
                    <br />
                    год назад {nOrDash(base.checks)}
                  </>
                ) : null}
              </small>
            </div>
            <div>
              <strong>{rub(cur.avg_check)}</strong>
              {compare ? <span className={toneClass(data.delta_pct?.avg_check)}>{pct(data.delta_pct?.avg_check)}</span> : null}
              <small>
                средний чек
                {compare ? (
                  <>
                    <br />
                    год назад {rub(base.avg_check)}
                  </>
                ) : null}
              </small>
            </div>
          </div>
        )}
        {data.chart?.kind !== "none" ? (
          <RevenueChart chart={data.chart} onPickDay={shown === "week" || shown === "month" ? onPickDay : undefined} />
        ) : null}
      </section>

      <TrafficBlock block={data.traffic_block} compare={compare} />

      {shown === "season" && !past ? <IntakeBlock intakes={data.intakes} /> : null}

      <section className="dash-card">
        <h3 className="dash-card__title">Из чего сложилась выручка</h3>
        <ul className={`sd-funnel${listMod}`}>
          {compare ? (
            <li className="sd-funnel__head" aria-hidden>
              <span></span>
              <strong></strong>
              <em></em>
              <small>год назад</small>
            </li>
          ) : null}
          {(data.funnel || []).map((row) => {
            const pending = Boolean(row.note);
            return (
              <li key={row.key} className={pending || row.value == null ? "is-muted" : ""}>
                <span>
                  {row.label}
                  {row.hint ? <small className="sd-funnel__hint">{row.hint}</small> : null}
                  {!compare && pending ? <small className="sd-funnel__hint">{row.note}</small> : null}
                </span>
                <strong>{row.value == null ? "—" : funnelValue(row, "value")}</strong>
                {!compare ? null : pending ? (
                  <em className="sd-funnel__note">{row.note}</em>
                ) : (
                  <>
                    <em className={toneClass(row.delta_pct)}>{pct(row.delta_pct)}</em>
                    <small>{row.base != null ? funnelValue(row, "base") : "—"}</small>
                  </>
                )}
              </li>
            );
          })}
        </ul>
      </section>

      <section className="dash-card">
        <h3 className="dash-card__title">Маржа и скидка</h3>
        {profitPending ? <p className="field-hint">Маржа за прошлый период загружается.</p> : null}
        <div className="sd-kpis">
          <div>
            <strong>{profit.margin_pct != null ? `${nOrDash(profit.margin_pct, 1)}%` : "—"}</strong>
            <span>маржа</span>
            {compare ? (
              <small>год назад {profitBase.margin_pct != null ? `${nOrDash(profitBase.margin_pct, 1)}%` : "—"}</small>
            ) : null}
          </div>
          <div>
            <strong>{profit.markup_pct != null ? `${nOrDash(profit.markup_pct, 1)}%` : "—"}</strong>
            <span>наценка</span>
            {compare ? (
              <small>год назад {profitBase.markup_pct != null ? `${nOrDash(profitBase.markup_pct, 1)}%` : "—"}</small>
            ) : null}
          </div>
          <div>
            <strong>{cur.markdown_units_pct != null ? `${nOrDash(cur.markdown_units_pct, 1)}%` : "—"}</strong>
            <span className={toneClass(data.delta_pct?.markdown_units_pct, true)}>уценка &gt;20%</span>
            <small>
              {compare ? `год назад ${data.base?.markdown_units_pct != null ? `${nOrDash(base.markdown_units_pct, 1)}%` : "—"} · ` : ""}
              скидка {nOrDash(cur.avg_discount_pct, 1)}%
              {compare && base.avg_discount_pct != null ? `, год назад ${nOrDash(base.avg_discount_pct, 1)}%` : ""}
            </small>
          </div>
        </div>
      </section>

      <section className="dash-card">
        <h3 className="dash-card__title">Клиенты A</h3>
        <div className="sd-kpis">
          {past ? (
            <>
              <div>
                <strong>{nOrDash(cur.buyers_named)}</strong>
                <span>клиентов</span>
              </div>
              <div>
                <strong>{rub(cur.revenue_a)}</strong>
                <span>выручка A</span>
              </div>
            </>
          ) : (
            <>
              <div>
                <strong>{nOrDash(weekly.active)}</strong>
                <span>в ритме</span>
                <small>новых {nOrDash(weekly.new_active)}</small>
              </div>
              <div>
                <strong>{nOrDash(weekly.watch)}</strong>
                <span>на контроле</span>
                <small>
                  {clients.returned_from_watch?.watch_size
                    ? `вернулись ${nOrDash(clients.returned_from_watch?.clients)} из ${nOrDash(clients.returned_from_watch?.watch_size)}`
                    : "после недельного среза"}
                </small>
              </div>
            </>
          )}
          <div>
            <strong>{nOrDash(cur.buyers_a)}</strong>
            {compare ? <span className={toneClass(data.delta_pct?.buyers_a)}>{pct(data.delta_pct?.buyers_a)}</span> : null}
            <small>A купили{compare ? `, год назад ${nOrDash(base.buyers_a)}` : ""}</small>
          </div>
        </div>
        {past ? null : <StatusBar aStatus={weekly.a_status} />}
        <ul className={`sd-abc${listMod}`}>
          {compare ? (
            <li className="sd-abc__head" aria-hidden>
              <span></span>
              <strong></strong>
              <em></em>
              <small>год назад</small>
            </li>
          ) : null}
          {["A", "B", "C"].map((seg) => (
            <li key={seg}>
              <span>{seg}</span>
              <strong>{share(cur.segments?.[seg]?.share_pct)}</strong>
              <em>{rub(cur.segments?.[seg]?.revenue)}</em>
              {compare ? <small>{share(base.segments?.[seg]?.share_pct)}</small> : null}
            </li>
          ))}
        </ul>
        <p className="field-hint">
          Доля именной выручки периода.{past ? "" : " Статусы A — срез последней недели."}
        </p>
      </section>

      {past ? null : (
        <section className="dash-card">
          <h3 className="dash-card__title">Полка</h3>
          <div className="sd-kpis">
            <div>
              <strong>{rub(stock.month_start?.cost)}</strong>
              <span>на {stock.month_start_day || "1-е"}</span>
              <small>год назад {rub(stock.month_start_ly?.cost)}</small>
            </div>
            <div>
              <strong>{rub(stock.boutique_now?.cost)}</strong>
              <span>бутик сейчас</span>
              <small>склад Сток {rub(stock.stock_now?.cost)}</small>
            </div>
            <div>
              <strong>{nOrDash(data.collection?.on_hand_units)}</strong>
              <span>новая коллекция, шт</span>
              <small>год назад {nOrDash(data.collection?.on_hand_units_ly)}</small>
            </div>
          </div>
          {weekly.months_of_stock ? (
            <p className="field-hint">Запас около {nOrDash(weekly.months_of_stock, 1)} мес продаж, по недельному срезу.</p>
          ) : null}
        </section>
      )}

      <section className="dash-card">
        <h3 className="dash-card__title">Каналы</h3>
        <ul className={`sd-channels${listMod}`}>
          {compare ? (
            <li className="sd-channels__head" aria-hidden>
              <span></span>
              <strong></strong>
              <em></em>
              <small>год назад</small>
            </li>
          ) : null}
          <li>
            <span>Бутик</span>
            <strong>{rub(data.channels?.boutique)}</strong>
            {compare ? (
              <>
                <em className={toneClass(data.boutique_delta_pct)}>{pct(data.boutique_delta_pct)}</em>
                <small>{rub(base.channels?.boutique)}</small>
              </>
            ) : null}
          </li>
          <li>
            <span>Отгрузки</span>
            <strong>{rub(data.channels?.demand)}</strong>
            {compare ? (
              <>
                <em className={toneClass(data.delta_pct?.demand_revenue)}>{pct(data.delta_pct?.demand_revenue)}</em>
                <small>{rub(base.channels?.demand)}</small>
              </>
            ) : null}
          </li>
          <li className="is-muted">
            <span>
              Аутлет
              {compare ? null : <small className="sd-funnel__hint">касса пока не работает</small>}
            </span>
            <strong>—</strong>
            {compare ? <em className="sd-channels__note">касса пока не работает</em> : null}
          </li>
        </ul>
      </section>
    </div>
  );
});

const CHECK_MS = 5 * 60 * 1000;
const SOON_MS = 5000;
const PERIOD_KEY = "store-dashboard-period";
const DEFAULT_PERIOD = "day";

let lastBoard = null;

function savedPeriod() {
  try {
    const id = sessionStorage.getItem(PERIOD_KEY);
    if (PERIODS.some((p) => p.id === id)) return id;
  } catch {
    /* хранилище недоступно — открываем день */
  }
  return DEFAULT_PERIOD;
}

export default function StoreDashboard() {
  const [period, setPeriod] = useState(savedPeriod);
  const [on, setOn] = useState(null);
  const [board, setBoard] = useState(lastBoard);
  const [err, setErr] = useState("");
  const [refreshing, setRefreshing] = useState(false);
  const [pastViews, setPastViews] = useState({});
  const [pastErr, setPastErr] = useState("");
  const [attempt, setAttempt] = useState(0);
  const [pull, setPull] = useState(0);
  const pullStart = useRef(null);

  const accept = useCallback((incoming) => {
    lastBoard = nextBoard(lastBoard, incoming);
    setBoard(lastBoard);
    setErr("");
  }, []);

  const running = board?.status === "running";

  useEffect(() => {
    let stopped = false;
    let turn = 0;
    let timer = null;
    async function check() {
      if (document.visibilityState !== "visible") return;
      const mine = ++turn;
      clearTimeout(timer);
      let soon = !lastBoard?.periods;
      try {
        const incoming = await fetchStoreBoard();
        if (stopped || mine !== turn) return;
        accept(incoming);
        const intakes = incoming.periods?.season?.intakes;
        const intakesPending = Boolean(incoming.periods) && intakes?.calc !== 2;
        soon = incoming.status === "running" || !incoming.periods || intakesPending;
      } catch (e) {
        if (stopped || mine !== turn) return;
        setErr(e.message);
        soon = true;
      }
      if (!stopped && mine === turn) timer = setTimeout(check, soon ? SOON_MS : CHECK_MS);
    }
    check();
    document.addEventListener("visibilitychange", check);
    return () => {
      stopped = true;
      turn += 1;
      clearTimeout(timer);
      document.removeEventListener("visibilitychange", check);
    };
  }, [accept]);

  useEffect(() => {
    try {
      sessionStorage.setItem(PERIOD_KEY, period);
    } catch {
      /* без хранилища вкладка просто не запомнится */
    }
  }, [period]);

  const current = board?.periods?.[period];
  const past = pastPeriod(period, on, current);
  const pastKey = past ? `${past.today}:${period}:${past.from}` : "";
  const pastView = pastViews[pastKey];
  const data = past ? pastView?.data : current;

  useEffect(() => {
    setPastErr("");
    if (!pastKey || (pastViews[pastKey] && !pastViews[pastKey].profit_pending)) return undefined;
    let active = true;
    const keep = (view) => active && setPastViews((all) => ({ ...all, [pastKey]: view }));
    (async () => {
      try {
        const view = await fetchStorePeriod(period, past.from, false);
        keep(view);
        if (active && view.profit_pending) keep(await fetchStorePeriod(period, past.from, true));
      } catch (e) {
        if (active) setPastErr(e.message);
      }
    })();
    return () => {
      active = false;
    };
  }, [pastKey, attempt, period]);

  async function onRefresh() {
    if (refreshing) return;
    setRefreshing(true);
    setErr("");
    setAttempt((n) => n + 1);
    try {
      accept(await refreshStoreDashboard());
    } catch (e) {
      setErr(e.message);
    } finally {
      setRefreshing(false);
    }
  }

  function onTouchStart(e) {
    pullStart.current = window.scrollY <= 0 ? e.touches[0].clientY : null;
  }
  function onTouchMove(e) {
    if (pullStart.current == null) return;
    const dy = e.touches[0].clientY - pullStart.current;
    setPull(dy > 0 && window.scrollY <= 0 ? Math.min(dy, 100) : 0);
  }
  function onTouchEnd() {
    if (pullStart.current == null) return;
    pullStart.current = null;
    if (pull >= 70) onRefresh();
    setPull(0);
  }

  const pickDay = useCallback((day) => {
    setOn(day);
    setPeriod("day");
  }, []);

  const error = err || (past && pastErr) || board?.error;

  return (
    <div className="sd" onTouchStart={onTouchStart} onTouchMove={onTouchMove} onTouchEnd={onTouchEnd} onTouchCancel={onTouchEnd}>
      {pull > 10 ? (
        <div className="sd-pull" style={{ height: `${pull / 2}px` }}>
          {pull >= 70 ? "Отпустите, чтобы обновить" : "Потяните, чтобы обновить"}
        </div>
      ) : null}

      <div className="sd-tabs" role="tablist" aria-label="Период">
        {PERIODS.map((p) => (
          <button
            key={p.id}
            type="button"
            role="tab"
            aria-selected={period === p.id}
            className={period === p.id ? "sd-tabs__btn is-active" : "sd-tabs__btn"}
            onClick={() => {
              setPeriod(p.id);
              setOn(null);
            }}
          >
            {p.label}
          </button>
        ))}
      </div>

      {current && BROWSABLE.has(period) ? <PeriodNav period={period} data={past || current} onPick={setOn} /> : null}

      <div className="sd-meta">
        {past ? (
          <button type="button" className="sd-now" onClick={() => setOn(null)}>
            Вернуться к сегодня
          </button>
        ) : (
          <span>{current && !BROWSABLE.has(period) ? `${shortDay(current.from)} — ${shortDay(current.to, true)}` : ""}</span>
        )}
        <button type="button" className="sd-refresh" onClick={onRefresh} disabled={refreshing} title="Обновить данные за сегодня">
          {refreshing ? "Обновляю…" : board?.generated_at ? `обновлено ${whenLabel(board.generated_at)}` : "Обновить"}
        </button>
      </div>

      {error ? <p className="error">{error}</p> : null}
      {running && board?.periods ? <p className="field-hint">Идёт утренняя сборка, цифры обновятся сами.</p> : null}
      {running && !board?.periods ? (
        <p className="loading">Собираю цифры из МойСклад, это займёт несколько минут.</p>
      ) : null}
      {board?.status === "empty" && !error ? (
        <p className="loading">Данных пока нет. Потяните экран вниз, чтобы собрать их.</p>
      ) : null}
      {(!board || past) && !data && !error ? <p className="loading">Загрузка…</p> : null}

      {data ? <StoreBody data={data} profitPending={Boolean(past && pastView?.profit_pending)} onPickDay={pickDay} /> : null}
    </div>
  );
}
