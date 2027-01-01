import { useState } from "react";
import { createBonusGrant } from "../api.js";
import { formatPhoneMask, normalizePhoneRu } from "../utils/masks.js";
import PhoneField from "./PhoneField.jsx";

export default function BonusGrantModal({ account, onClose, onCreated }) {
  const [form, setForm] = useState({
    name: account?.name || "",
    last_name: account?.last_name || "",
    phone: account?.phone ? formatPhoneMask(account.phone) : "",
    amount: "",
    months: "3",
    campaign: "",
    comment: "",
  });
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  function setField(name, value) {
    setForm((prev) => ({ ...prev, [name]: value }));
  }

  async function onSubmit(event) {
    event.preventDefault();
    setError("");
    const phone = normalizePhoneRu(form.phone);
    if (!phone) {
      setError("Укажите корректный телефон");
      return;
    }
    const amount = Number(form.amount);
    if (!Number.isInteger(amount) || amount < 1 || amount > 100000) {
      setError("Сумма — целое число от 1 до 100 000");
      return;
    }
    const months = Number(form.months);
    if (!Number.isInteger(months) || months < 1 || months > 24) {
      setError("Срок — от 1 до 24 месяцев");
      return;
    }
    setLoading(true);
    try {
      await createBonusGrant({
        phone,
        amount,
        months,
        campaign: form.campaign.trim() || null,
        comment: form.comment.trim() || null,
        name: form.name.trim() || null,
        last_name: form.last_name.trim() || null,
      });
      onCreated();
    } catch (err) {
      setError(err.message || "Не удалось начислить бонусы");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="modal-backdrop" onMouseDown={onClose}>
      <div className="modal-sheet" onMouseDown={(event) => event.stopPropagation()}>
        <h2>Начислить бонусы</h2>
        <form className="form-stack" onSubmit={onSubmit}>
          <label>
            Имя
            <input value={form.name} onChange={(event) => setField("name", event.target.value)} />
          </label>
          <label>
            Фамилия
            <input value={form.last_name} onChange={(event) => setField("last_name", event.target.value)} />
          </label>
          <PhoneField
            label="Телефон"
            value={form.phone}
            onChange={(value) => setField("phone", value)}
            required
          />
          <label>
            Сумма, ₽
            <input
              type="number"
              min="1"
              max="100000"
              step="1"
              required
              value={form.amount}
              onChange={(event) => setField("amount", event.target.value)}
            />
          </label>
          <label>
            Срок, месяцев
            <input
              type="number"
              min="1"
              max="24"
              value={form.months}
              onChange={(event) => setField("months", event.target.value)}
            />
            <span className="field-hint">По умолчанию три календарных месяца</span>
          </label>
          <label>
            Кампания
            <input value={form.campaign} onChange={(event) => setField("campaign", event.target.value)} />
          </label>
          <label>
            Комментарий
            <input value={form.comment} onChange={(event) => setField("comment", event.target.value)} />
          </label>
          {error ? <p className="error">{error}</p> : null}
          <div className="modal-actions">
            <button type="button" className="secondary" onClick={onClose}>
              Отмена
            </button>
            <button type="submit" disabled={loading}>
              {loading ? "Начисление…" : "Начислить"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
