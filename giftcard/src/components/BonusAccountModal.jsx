import { useEffect, useState } from "react";
import { cancelBonusGrant, getBonusAccount, updateBonusAccount } from "../api.js";
import BonusQuoteModal from "./BonusQuoteModal.jsx";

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
  return [row.name, row.last_name].filter(Boolean).join(" ").trim() || row.phone;
}

const KIND_LABEL = {
  GRANT: "Начисление",
  SPEND: "Списание",
  RETURN: "Возврат",
  CANCEL: "Отмена",
};

export default function BonusAccountModal({ accountId, onClose, onChanged }) {
  const [account, setAccount] = useState(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [discount, setDiscount] = useState("");
  const [cancelGrant, setCancelGrant] = useState(null);
  const [reason, setReason] = useState("");
  const [quoting, setQuoting] = useState(false);
  const [notes, setNotes] = useState("");
  const [sex, setSex] = useState("");

  async function reload() {
    setLoading(true);
    setError("");
    try {
      const data = await getBonusAccount(accountId);
      setAccount(data);
      setDiscount(data.discount_percent ? String(data.discount_percent) : "");
      setNotes(data.notes || "");
      setSex(data.sex || "");
    } catch (err) {
      setError(err.message || "Не удалось открыть карточку");
    } finally {
      setLoading(false);
    }
  }

  useEffect(() => {
    reload();
  }, [accountId]);

  async function saveDiscount() {
    setSaving(true);
    setError("");
    try {
      const data = await updateBonusAccount(accountId, {
        discount_percent: discount ? Number(discount) : null,
      });
      setAccount(data);
      onChanged();
    } catch (err) {
      setError(err.message || "Не удалось сохранить скидку");
    } finally {
      setSaving(false);
    }
  }

  async function saveProfile() {
    setSaving(true);
    setError("");
    try {
      const data = await updateBonusAccount(accountId, {
        sex: sex || null,
        notes,
      });
      setAccount(data);
      setNotes(data.notes || "");
      setSex(data.sex || "");
      onChanged();
    } catch (err) {
      setError(err.message || "Не удалось сохранить заметку");
    } finally {
      setSaving(false);
    }
  }

  function buyGenderText(value) {
    if (value === "women") return "женские вещи";
    if (value === "men") return "мужские вещи";
    if (value === "both") return "мужские и женские вещи";
    return "покупок пока нет";
  }

  async function confirmCancel(event) {
    event.preventDefault();
    if (!reason.trim()) {
      setError("Укажите причину отмены");
      return;
    }
    setSaving(true);
    setError("");
    try {
      const data = await cancelBonusGrant(cancelGrant.id, reason.trim());
      setAccount(data);
      setCancelGrant(null);
      setReason("");
      onChanged();
    } catch (err) {
      setError(err.message || "Не удалось отменить остаток");
    } finally {
      setSaving(false);
    }
  }

  return (
    <div className="modal-backdrop" onMouseDown={onClose}>
      <div
        className="modal-sheet modal-sheet-wide"
        onMouseDown={(event) => event.stopPropagation()}
      >
        {loading ? <p className="empty">Загрузка…</p> : null}
        {error ? <p className="error">{error}</p> : null}
        {account ? (
          <>
            <h2>{clientName(account)}</h2>
            <p className="account-meta">
              {account.phone}
              {" · "}
              баланс {formatMoney(account.balance)} ₽
              {account.nearest_expires_on
                ? ` · ближайший срок ${formatShortDate(account.nearest_expires_on)}`
                : ""}
            </p>

            <div className="form-stack account-discount">
              <label>
                Скидка клиента
                <select value={discount} onChange={(event) => setDiscount(event.target.value)}>
                  <option value="">без скидки</option>
                  <option value="5">5%</option>
                  <option value="10">10%</option>
                  <option value="15">15%</option>
                </select>
              </label>
              <div className="modal-actions">
                <button type="button" className="secondary" onClick={() => setQuoting(true)}>
                  Расчёт чека
                </button>
                <button type="button" disabled={saving} onClick={saveDiscount}>
                  {saving ? "Сохранение…" : "Сохранить скидку"}
                </button>
              </div>
            </div>

            <div className="form-stack account-discount">
              <label>
                Пол
                <select value={sex} onChange={(event) => setSex(event.target.value)}>
                  <option value="">не указан</option>
                  <option value="FEMALE">женский</option>
                  <option value="MALE">мужской</option>
                </select>
              </label>
              <label>
                Заметка
                <textarea
                  rows={4}
                  value={notes}
                  onChange={(event) => setNotes(event.target.value)}
                  placeholder="Предпочтения, размеры, особенности"
                />
              </label>
              <p className="account-meta">
                Покупки: {buyGenderText(account.purchase_profile?.buy_gender)}
                {account.purchase_profile?.brands?.length
                  ? ` · ${account.purchase_profile.brands.join(", ")}`
                  : ""}
                {account.purchase_profile?.sizes
                  ? ` · ${Object.entries(account.purchase_profile.sizes)
                      .map(([key, value]) => `${key} ${value}`)
                      .join("; ")}`
                  : ""}
              </p>
              <div className="modal-actions">
                <button type="button" disabled={saving} onClick={saveProfile}>
                  {saving ? "Сохранение…" : "Сохранить заметку"}
                </button>
              </div>
            </div>

            <h3 className="account-section">Начисления</h3>
            <div className="table-wrap">
              <table className="certs">
                <thead>
                  <tr>
                    <th>Сумма</th>
                    <th>Срок</th>
                    <th>Кампания</th>
                    <th>Статус</th>
                    <th></th>
                  </tr>
                </thead>
                <tbody>
                  {(account.grants || []).length === 0 ? (
                    <tr>
                      <td colSpan={5}>Начислений нет</td>
                    </tr>
                  ) : (
                    account.grants.map((grant) => (
                      <tr key={grant.id}>
                        <td className="cell-stack">
                          <span>{formatMoney(grant.amount)} ₽</span>
                          <span className="cell-sub">остаток {formatMoney(grant.remaining)} ₽</span>
                        </td>
                        <td className="cell-stack">
                          <span>{formatShortDate(grant.issued_on)}</span>
                          <span className="cell-sub">до {formatShortDate(grant.expires_on)}</span>
                        </td>
                        <td>{grant.campaign || "—"}</td>
                        <td className={`nowrap status-${grant.status}`}>{grant.status}</td>
                        <td>
                          {grant.status === "ACTIVE" ? (
                            <button
                              type="button"
                              className="secondary icon-btn"
                              onClick={() => {
                                setCancelGrant(grant);
                                setReason("");
                              }}
                            >
                              Отменить остаток
                            </button>
                          ) : null}
                        </td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>

            {cancelGrant ? (
              <form className="form-stack cancel-box" onSubmit={confirmCancel}>
                <label>
                  Причина отмены остатка {formatMoney(cancelGrant.remaining)} ₽
                  <input
                    value={reason}
                    onChange={(event) => setReason(event.target.value)}
                    required
                  />
                </label>
                <div className="modal-actions">
                  <button
                    type="button"
                    className="secondary"
                    onClick={() => {
                      setCancelGrant(null);
                      setReason("");
                    }}
                  >
                    Не отменять
                  </button>
                  <button type="submit" disabled={saving}>
                    Отменить остаток
                  </button>
                </div>
              </form>
            ) : null}

            <h3 className="account-section">Журнал</h3>
            <div className="table-wrap">
              <table className="certs">
                <thead>
                  <tr>
                    <th>Когда</th>
                    <th>Операция</th>
                    <th>Сумма</th>
                    <th>Сотрудник</th>
                    <th>Комментарий</th>
                  </tr>
                </thead>
                <tbody>
                  {(account.operations || []).length === 0 ? (
                    <tr>
                      <td colSpan={5}>Записей нет</td>
                    </tr>
                  ) : (
                    account.operations.map((row) => (
                      <tr key={row.id}>
                        <td className="nowrap">{formatShortDate(row.created_at)}</td>
                        <td>{KIND_LABEL[row.kind] || row.kind}</td>
                        <td className="nowrap">{formatMoney(row.delta)} ₽</td>
                        <td>{row.employee || "—"}</td>
                        <td>{row.comment || "—"}</td>
                      </tr>
                    ))
                  )}
                </tbody>
              </table>
            </div>
          </>
        ) : null}

        <div className="modal-actions">
          <button type="button" className="secondary" onClick={onClose}>
            Закрыть
          </button>
        </div>
      </div>

      {quoting && account ? (
        <BonusQuoteModal account={account} onClose={() => setQuoting(false)} />
      ) : null}
    </div>
  );
}
