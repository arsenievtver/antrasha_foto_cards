import { useEffect, useMemo, useState } from "react";
import { Link } from "react-router-dom";
import { convertCertificateToBonuses, listCertificates, updateCertificate } from "../api.js";
import CertificateFormModal from "../components/CertificateFormModal.jsx";
import Switch from "../components/Switch.jsx";
import ChargeModal from "../components/ChargeModal.jsx";
import SmsModal from "../components/SmsModal.jsx";

function formatShortDate(value) {
  if (!value) return "—";
  const [year, month, day] = String(value).slice(0, 10).split("-");
  if (!year || !month || !day) return "—";
  return `${day}.${month}.${year.slice(-2)}`;
}

function expirationText(cert) {
  if (cert.indefinite) return "бессрочно";
  if (!cert.created_at || !cert.period) return "—";
  const [year, month, day] = String(cert.created_at).slice(0, 10).split("-").map(Number);
  const date = new Date(year, month - 1, day);
  date.setDate(date.getDate() + cert.period);
  const dd = String(date.getDate()).padStart(2, "0");
  const mm = String(date.getMonth() + 1).padStart(2, "0");
  const yy = String(date.getFullYear()).slice(-2);
  return `до ${dd}.${mm}.${yy}`;
}

function formatMoney(value) {
  if (value === null || value === undefined || value === "") return "—";
  return Number(value).toLocaleString("ru-RU");
}

function ownerName(cert) {
  return [cert.name, cert.last_name].filter(Boolean).join(" ").trim();
}

function kindLabel(kind) {
  if (kind === "paid") return "оплаченный";
  if (kind === "marketing") return "маркетинговый";
  return "не указан";
}

export default function CertificatesPage() {
  const [rows, setRows] = useState([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [query, setQuery] = useState("");
  const [onlyActive, setOnlyActive] = useState(true);
  const [onlyUnsetKind, setOnlyUnsetKind] = useState(false);
  const [creating, setCreating] = useState(false);
  const [chargeCert, setChargeCert] = useState(null);
  const [smsCert, setSmsCert] = useState(null);
  const [bonusBusyId, setBonusBusyId] = useState("");

  async function reload() {
    setLoading(true);
    setError("");
    try {
      setRows(await listCertificates());
    } catch (err) {
      setError(err.message || "Не удалось загрузить сертификаты");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    reload();
  }, []);

  const visible = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return rows.filter((cert) => {
      if (onlyActive && cert.status !== "ACTIVE") return false;
      if (onlyUnsetKind && cert.kind) return false;
      if (!needle) return true;
      return [cert.code, cert.phone, cert.name, cert.last_name, cert.giver_name, cert.giver_phone, cert.employee, cert.description]
        .filter(Boolean)
        .some((value) => String(value).toLowerCase().includes(needle));
    });
  }, [rows, query, onlyActive, onlyUnsetKind]);

  async function setKind(cert, kind) {
    setError("");
    try {
      await updateCertificate(cert.id, { kind });
      await reload();
    } catch (err) {
      setError(err.message || "Не удалось указать вид");
    }
  }

  async function toBonuses(cert) {
    const ok = window.confirm(
      `Перевести сертификат ${cert.code} в бонусы? Остаток на сертификате обнулится.`,
    );
    if (!ok) return;
    setError("");
    setBonusBusyId(cert.id);
    try {
      await convertCertificateToBonuses(cert.id);
      await reload();
    } catch (err) {
      setError(err.message || "Не удалось перевести сертификат в бонусы");
    } finally {
      setBonusBusyId("");
    }
  }

  return (
    <>
      <div className="toolbar">
        <input
          type="search"
          placeholder="Поиск по коду, телефону, имени"
          value={query}
          onChange={(event) => setQuery(event.target.value)}
        />
        <Switch
          label="Только действующие"
          checked={onlyActive}
          onChange={setOnlyActive}
        />
        <Switch
          label="Вид не указан"
          checked={onlyUnsetKind}
          onChange={setOnlyUnsetKind}
        />
        <button type="button" onClick={() => setCreating(true)}>
          Создать сертификат
        </button>
      </div>

      {loading ? <p className="empty">Загрузка…</p> : null}
      {error ? <p className="error">{error}</p> : null}

      {!loading && !error ? (
        <div className="table-wrap">
          <table className="certs">
            <thead>
              <tr>
                <th>Код</th>
                <th>Сумма</th>
                <th>Вид</th>
                <th>Описание</th>
                <th>Кому</th>
                <th>От кого</th>
                <th>Сотрудник</th>
                <th>Даты</th>
                <th>Статус</th>
                <th></th>
              </tr>
            </thead>
            <tbody>
              {visible.length === 0 ? (
                <tr>
                  <td colSpan={10}>Нет сертификатов</td>
                </tr>
              ) : (
                visible.map((cert) => (
                  <tr key={cert.id}>
                    <td className="nowrap">
                      <Link to={`/c/${cert.public_slug}`} target="_blank" rel="noreferrer">
                        {cert.code}
                      </Link>
                    </td>
                    <td className="cell-stack">
                      <span>{formatMoney(cert.nominal)} ₽</span>
                      <span className="cell-sub">остаток {formatMoney(cert.amount)} ₽</span>
                    </td>
                    <td className="nowrap">
                      {cert.kind ? (
                        kindLabel(cert.kind)
                      ) : (
                        <select
                          value=""
                          onChange={(event) => {
                            if (event.target.value) setKind(cert, event.target.value);
                          }}
                        >
                          <option value="">Указать вид</option>
                          <option value="paid">Оплаченный</option>
                          <option value="marketing">Маркетинговый</option>
                        </select>
                      )}
                    </td>
                    <td className="cell-desc">{cert.description || "—"}</td>
                    <td className="cell-stack">
                      {ownerName(cert) ? <span>{ownerName(cert)}</span> : null}
                      <span className={ownerName(cert) ? "cell-sub" : undefined}>{cert.phone || "—"}</span>
                    </td>
                    <td className="cell-stack">
                      {cert.giver_name || cert.giver_phone ? (
                        <>
                          {cert.giver_name ? <span>{cert.giver_name}</span> : null}
                          {cert.giver_phone ? (
                            <span className={cert.giver_name ? "cell-sub" : undefined}>{cert.giver_phone}</span>
                          ) : null}
                        </>
                      ) : (
                        "—"
                      )}
                    </td>
                    <td className="nowrap">{cert.employee || "—"}</td>
                    <td className="cell-stack">
                      <span>{formatShortDate(cert.created_at)}</span>
                      <span className="cell-sub">{expirationText(cert)}</span>
                    </td>
                    <td className={`nowrap status-${cert.status}`}>{cert.status}</td>
                    <td>
                      <div className="row-actions">
                        <button type="button" className="secondary icon-btn" onClick={() => setSmsCert(cert)}>
                          СМС
                        </button>
                        {cert.kind === "marketing" ? (
                          <button
                            type="button"
                            className="secondary icon-btn"
                            disabled={cert.status !== "ACTIVE" || bonusBusyId === cert.id}
                            onClick={() => toBonuses(cert)}
                          >
                            В бонусы
                          </button>
                        ) : null}
                        <button
                          type="button"
                          className="icon-btn"
                          disabled={cert.status !== "ACTIVE"}
                          onClick={() => setChargeCert(cert)}
                        >
                          Списать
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

      {creating ? (
        <CertificateFormModal
          onClose={() => setCreating(false)}
          onCreated={() => {
            setCreating(false);
            reload();
          }}
        />
      ) : null}
      {chargeCert ? (
        <ChargeModal
          certificate={chargeCert}
          onClose={() => setChargeCert(null)}
          onDone={() => {
            setChargeCert(null);
            reload();
          }}
        />
      ) : null}
      {smsCert ? <SmsModal certificate={smsCert} onClose={() => setSmsCert(null)} /> : null}
    </>
  );
}
