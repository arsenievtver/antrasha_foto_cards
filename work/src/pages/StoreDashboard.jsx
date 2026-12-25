import { useCallback, useEffect, useRef, useState } from "react";
import { fetchStoreDashboard, refreshStoreDashboard } from "../api.js";
import { num } from "../utils/money.js";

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

function funnelValue(row, field) {
  const value = row[field];
  if (row.key === "avg_item" || row.key === "avg_check" || row.key === "median_check") return rub(value);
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

function RevenueChart({ chart }) {
  const labels = chart?.labels || [];
  const current = chart?.current || [];
  const max = Math.max(1, num(chart?.y_max) || Math.max(1, ...current));
  if (!labels.length || chart?.kind === "none") return null;
  const avg = chart?.average;
  const kind = chart?.kind || "line";
  const overlays = chart?.overlays || [];
  const asLine = kind === "overlay";
  const compactOverlays = overlays.length > 6;
  return (
    <div className={`sd-chart sd-chart--${kind}${compactOverlays ? " sd-chart--year" : ""}`} aria-label="Выручка">
      {chart.caption ? <p className="sd-chart__caption">{chart.caption}</p> : null}
      <div className="sd-chart__frame">
        <div className="sd-chart__y" aria-hidden>
          {[...(chart.y_ticks || [])].reverse().map((tick) => (
            <span key={String(tick)}>{axisRub(tick)}</span>
          ))}
        </div>
        <div className="sd-chart__main">
          <div className="sd-chart__plot">
            <div className="sd-chart__canvas">
            {(chart.y_ticks || []).map((tick) => (
              <i
                key={`g-${tick}`}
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
                  <div key={`${label}-${i}`} className={`sd-chart__col${today ? " is-today" : ""}${peak ? " is-peak" : ""}`}>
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

export default function StoreDashboard() {
  const [period, setPeriod] = useState("season");
  const [payload, setPayload] = useState(null);
  const [err, setErr] = useState("");
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const pullStart = useRef(null);
  const pollRef = useRef(null);

  const load = useCallback(async (nextPeriod = period) => {
    const data = await fetchStoreDashboard(nextPeriod);
    setPayload(data);
    return data;
  }, [period]);

  useEffect(() => {
    let active = true;
    setLoading(true);
    setErr("");
    load(period)
      .catch((e) => {
        if (active) setErr(e.message);
      })
      .finally(() => {
        if (active) setLoading(false);
      });
    return () => {
      active = false;
    };
  }, [period, load]);

  useEffect(() => {
    if (payload?.status !== "running") {
      if (pollRef.current) {
        clearInterval(pollRef.current);
        pollRef.current = null;
      }
      setRefreshing(false);
      return undefined;
    }
    setRefreshing(true);
    pollRef.current = setInterval(() => {
      load(period).catch(() => {});
    }, 4000);
    return () => {
      if (pollRef.current) clearInterval(pollRef.current);
    };
  }, [payload?.status, period, load]);

  async function onRefresh() {
    setRefreshing(true);
    setErr("");
    try {
      await refreshStoreDashboard();
      await load(period);
    } catch (e) {
      setErr(e.message);
      setRefreshing(false);
    }
  }

  function onTouchStart(e) {
    if (window.scrollY <= 0) pullStart.current = e.touches[0].clientY;
  }
  function onTouchEnd(e) {
    if (pullStart.current == null) return;
    const dy = e.changedTouches[0].clientY - pullStart.current;
    pullStart.current = null;
    if (dy > 70) onRefresh();
  }

  const data = payload?.data;
  const cur = data?.current || {};
  const profit = data?.profit || {};
  const profitBase = data?.profit_base || {};
  const clients = data?.clients || {};
  const weekly = clients.weekly || {};
  const stock = data?.stock || {};

  return (
    <div className="sd" onTouchStart={onTouchStart} onTouchEnd={onTouchEnd}>
      <div className="sd-tabs" role="tablist" aria-label="Период">
        {PERIODS.map((p) => (
          <button
            key={p.id}
            type="button"
            role="tab"
            aria-selected={period === p.id}
            className={period === p.id ? "sd-tabs__btn is-active" : "sd-tabs__btn"}
            onClick={() => setPeriod(p.id)}
          >
            {p.label}
          </button>
        ))}
      </div>

      <div className="sd-meta">
        <span>
          {data ? `${data.from} — ${data.to}` : "Снимок магазина"}
          {payload?.generated_at ? ` · ${whenLabel(payload.generated_at)}` : ""}
        </span>
        <button type="button" className="sd-refresh" onClick={onRefresh} disabled={refreshing}>
          {refreshing ? "Обновляю…" : "Обновить"}
        </button>
      </div>

      {loading && !data ? <p className="loading">Загрузка…</p> : null}
      {err ? <p className="error">{err}</p> : null}
      {!loading && !data && payload?.status === "running" ? (
        <p className="loading">Собираю цифры из МойСклад, это займёт несколько минут.</p>
      ) : null}
      {!loading && !data && payload?.error ? <p className="error">{payload.error}</p> : null}
      {!loading && !data && payload?.status === "empty" && !payload?.error ? (
        <p className="loading">Снимок ещё не собран. Нажмите «Обновить».</p>
      ) : null}

      {data ? (
        <>
          <section className={`sd-diag sd-diag--${data.diagnosis?.tone || "neutral"}`}>
            <h2>{data.diagnosis?.title}</h2>
            <p>{data.diagnosis?.text}</p>
          </section>

          <section className="dash-card">
            <h3 className="dash-card__title">Выручка бутика</h3>
            {period === "day" ? (
              <div className="sd-kpis sd-kpis--day">
                <div>
                  <strong>{rub(cur.revenue)}</strong>
                  <span className={toneClass(data.revenue_vs_median)}>{pct(data.revenue_vs_median)}</span>
                  <small>к медиане тех же дней за 8 недель</small>
                </div>
              </div>
            ) : (
              <div className="sd-kpis">
                <div>
                  <strong>{rub(cur.revenue)}</strong>
                  <span className={toneClass(data.delta_pct?.revenue)}>{pct(data.delta_pct?.revenue)}</span>
                  <small>
                    год назад
                    <br />
                    {rub(data.base?.revenue)}
                  </small>
                </div>
                <div>
                  <strong>{nOrDash(cur.checks)}</strong>
                  <span className={toneClass(data.delta_pct?.checks)}>{pct(data.delta_pct?.checks)}</span>
                  <small>
                    чеков
                    <br />
                    год назад {nOrDash(data.base?.checks)}
                  </small>
                </div>
                <div>
                  <strong>{rub(cur.avg_check)}</strong>
                  <span className={toneClass(data.delta_pct?.avg_check)}>{pct(data.delta_pct?.avg_check)}</span>
                  <small>
                    средний чек
                    <br />
                    год назад {rub(data.base?.avg_check)}
                  </small>
                </div>
              </div>
            )}
            {data.chart?.kind !== "none" ? <RevenueChart chart={data.chart} /> : null}
          </section>

          <section className="dash-card">
            <h3 className="dash-card__title">Из чего сложилась выручка</h3>
            <ul className="sd-funnel">
              <li className="sd-funnel__head" aria-hidden>
                <span></span>
                <strong></strong>
                <em></em>
                <small>год назад</small>
              </li>
              {(data.funnel || []).map((row) => {
                const pending = Boolean(row.note);
                return (
                  <li key={row.key} className={pending || row.value == null ? "is-muted" : ""}>
                    <span>{row.label}</span>
                    <strong>{row.value == null ? "—" : funnelValue(row, "value")}</strong>
                    {pending ? (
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
            <div className="sd-kpis">
              <div>
                <strong>{profit.margin_pct != null ? `${nOrDash(profit.margin_pct, 1)}%` : "—"}</strong>
                <span>маржа</span>
                <small>год назад {profitBase.margin_pct != null ? `${nOrDash(profitBase.margin_pct, 1)}%` : "—"}</small>
              </div>
              <div>
                <strong>{profit.markup_pct != null ? `${nOrDash(profit.markup_pct, 1)}%` : "—"}</strong>
                <span>наценка</span>
                <small>год назад {profitBase.markup_pct != null ? `${nOrDash(profitBase.markup_pct, 1)}%` : "—"}</small>
              </div>
              <div>
                <strong>{cur.markdown_units_pct != null ? `${nOrDash(cur.markdown_units_pct, 1)}%` : "—"}</strong>
                <span className={toneClass(data.delta_pct?.markdown_units_pct, true)}>уценка &gt;20%</span>
                <small>
                  год назад {data.base?.markdown_units_pct != null ? `${nOrDash(data.base.markdown_units_pct, 1)}%` : "—"}
                  {" · "}скидка {nOrDash(cur.avg_discount_pct, 1)}%
                  {data.base?.avg_discount_pct != null ? `, год назад ${nOrDash(data.base.avg_discount_pct, 1)}%` : ""}
                </small>
              </div>
            </div>
          </section>

          <section className="dash-card">
            <h3 className="dash-card__title">Клиенты A</h3>
            <div className="sd-kpis">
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
              <div>
                <strong>{nOrDash(cur.buyers_a)}</strong>
                <span className={toneClass(data.delta_pct?.buyers_a)}>{pct(data.delta_pct?.buyers_a)}</span>
                <small>A купили, год назад {nOrDash(data.base?.buyers_a)}</small>
              </div>
            </div>
            <StatusBar aStatus={weekly.a_status} />
            <ul className="sd-abc">
              <li className="sd-abc__head" aria-hidden>
                <span></span>
                <strong></strong>
                <em></em>
                <small>год назад</small>
              </li>
              {["A", "B", "C"].map((seg) => (
                <li key={seg}>
                  <span>{seg}</span>
                  <strong>{nOrDash(cur.segments?.[seg]?.share_pct, 1)}%</strong>
                  <em>{rub(cur.segments?.[seg]?.revenue)}</em>
                  <small>{nOrDash(data.base?.segments?.[seg]?.share_pct, 1)}%</small>
                </li>
              ))}
            </ul>
            <p className="field-hint">Доля именной выручки периода. Статусы A — срез последней недели.</p>
          </section>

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

          <section className="dash-card">
            <h3 className="dash-card__title">Каналы</h3>
            <ul className="sd-channels">
              <li className="sd-channels__head" aria-hidden>
                <span></span>
                <strong></strong>
                <em></em>
                <small>год назад</small>
              </li>
              <li>
                <span>Бутик</span>
                <strong>{rub(data.channels?.boutique)}</strong>
                <em className={toneClass(data.delta_pct?.revenue)}>{pct(data.delta_pct?.revenue)}</em>
                <small>{rub(data.base?.channels?.boutique)}</small>
              </li>
              <li>
                <span>Отгрузки</span>
                <strong>{rub(data.channels?.demand)}</strong>
                <em className={toneClass(data.delta_pct?.demand_revenue)}>{pct(data.delta_pct?.demand_revenue)}</em>
                <small>{rub(data.base?.channels?.demand)}</small>
              </li>
              <li className="is-muted">
                <span>Аутлет</span>
                <strong>—</strong>
                <em className="sd-channels__note">касса пока не работает</em>
              </li>
            </ul>
          </section>
        </>
      ) : null}
    </div>
  );
}
