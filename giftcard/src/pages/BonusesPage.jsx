import { useEffect, useState } from "react";
import { listBonusAccounts, syncBonusClients } from "../api.js";
import BonusAccountModal from "../components/BonusAccountModal.jsx";
import BonusGrantModal from "../components/BonusGrantModal.jsx";

function formatShortDate(value) {
  if (!value) return "—";
  const [year, month, day] = String(value).slice(0, 10).split("-");
  if (!year || !month || !day) return "—";
  return `${day}.${month}.${year.slice(-2)}`;
}

function formatMoney(value) {
  if (value === null || value === undefined || value === "") return "—";
  return Number(value).toLocaleString("ru-RU");
}

function clientName(row) {
  return [row.name, row.last_name].filter(Boolean).join(" ").trim();
}

function discountText(value) {
  return value ? `${value}%` : "без скидки";
}

export default function BonusesPage() {
  const [rows, setRows] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [query, setQuery] = useState("");
  const [granting, setGranting] = useState(false);
  const [openId, setOpenId] = useState(null);
  const [syncing, setSyncing] = useState(false);

  async function reload(nextQuery = query) {
    setLoading(true);
    setError("");
    try {
      setRows(await listBonusAccounts({ query: nextQuery, limit: 100 }));
    } catch (err) {
      setError(err.message || "Не удалось загрузить клиентов");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    reload("");
  }, []);

  function onSearch(event) {
    event.preventDefault();
    reload(query);
  }

  return (
    <>
      <form className="toolbar" onSubmit={onSearch}>
        <input
          type="search"
          placeholder="Поиск по телефону, имени или заметке"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
        />
        <button type="submit" className="secondary">
          Найти
        </button>
        <button type="button" onClick={() => setGranting(true)}>
          Начислить
        </button>
        <button
          type="button"
          className="secondary"
          disabled={syncing}
          onClick={async () => {
            setSyncing(true);
            setError("");
            try {
              await syncBonusClients();
              await reload();
            } catch (err) {
              setError(err.message || "Не удалось забрать клиентов из МойСклад");
            } finally {
              setSyncing(false);
            }
          }}
        >
          {syncing ? "Синхронизация…" : "Забрать из МойСклад"}
        </button>
      </form>

      {loading ? <p className="empty">Загрузка…</p> : null}
      {error ? <p className="error">{error}</p> : null}

      {!loading && !error ? (
        <div className="table-wrap">
          <table className="certs">
            <thead>
              <tr>
                <th>Клиент</th>
                <th>Баланс</th>
                <th>Срок</th>
                <th>Скидка</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {rows.length === 0 ? (
                <tr>
                  <td colSpan={5}>Нет клиентов</td>
                </tr>
              ) : (
                rows.map((row) => (
                  <tr key={row.id}>
                    <td className="cell-stack">
                      {clientName(row) ? <span>{clientName(row)}</span> : null}
                      <span className={clientName(row) ? "cell-sub" : undefined}>{row.phone}</span>
                    </td>
                    <td className="nowrap">{formatMoney(row.balance)} ₽</td>
                    <td className="nowrap">
                      {row.nearest_expires_on ? `до ${formatShortDate(row.nearest_expires_on)}` : "—"}
                    </td>
                    <td className="nowrap">{discountText(row.discount_percent)}</td>
                    <td>
                      <div className="row-actions">
                        <button
                          type="button"
                          className="secondary icon-btn"
                          onClick={() => setGranting(row)}
                        >
                          Начислить
                        </button>
                        <button type="button" className="icon-btn" onClick={() => setOpenId(row.id)}>
                          Открыть
                        </button>
                      </div>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      ) : null}

      {granting ? (
        <BonusGrantModal
          account={granting === true ? null : granting}
          onClose={() => setGranting(false)}
          onCreated={() => {
            setGranting(false);
            reload();
          }}
        />
      ) : null}
      {openId ? (
        <BonusAccountModal
          accountId={openId}
          onClose={() => setOpenId(null)}
          onChanged={() => reload()}
        />
      ) : null}
    </>
  );
}
