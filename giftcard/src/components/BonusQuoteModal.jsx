import { useState } from "react";
import { quoteBonusCheck } from "../api.js";

function formatMoney(value) {
  if (value === null || value === undefined || value === "") return "—";
  return Number(value).toLocaleString("ru-RU", {
    minimumFractionDigits: Number(value) % 1 ? 2 : 0,
    maximumFractionDigits: 2,
  });
}

export default function BonusQuoteModal({ account, onClose }) {
  const [listAmount, setListAmount] = useState("");
  const [discount, setDiscount] = useState(
    account.discount_percent ? String(account.discount_percent) : "",
  );
  const [requested, setRequested] = useState("");
  const [quote, setQuote] = useState(null);
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  async function onSubmit(event) {
    event.preventDefault();
    setError("");
    const amount = Number(listAmount);
    if (!amount || amount <= 0) {
      setError("Укажите сумму чека");
      return;
    }
    setLoading(true);
    try {
      const body = {
        account_id: account.id,
        list_amount: amount,
        discount_percent: discount ? Number(discount) : null,
      };
      if (requested !== "") body.bonus_requested = Number(requested);
      setQuote(await quoteBonusCheck(body));
    } catch (err) {
      setQuote(null);
      setError(err.message || "Не удалось рассчитать чек");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="modal-backdrop modal-backdrop-nested" onMouseDown={onClose}>
      <div className="modal-sheet" onMouseDown={(event) => event.stopPropagation()}>
        <h2>Расчёт чека</h2>
        <p className="quote-note">
          Это расчёт. Бонусы не списываются.
        </p>
        <form className="form-stack" onSubmit={onSubmit}>
          <label>
            Сумма чека, ₽
            <input
              type="number"
              min="0.01"
              step="0.01"
              required
              value={listAmount}
              onChange={(event) => setListAmount(event.target.value)}
            />
          </label>
          <label>
            Скидка
            <select value={discount} onChange={(event) => setDiscount(event.target.value)}>
              <option value="">без скидки</option>
              <option value="5">5%</option>
              <option value="10">10%</option>
              <option value="15">15%</option>
            </select>
          </label>
          <label>
            Бонусы к списанию
            <input
              type="number"
              min="0"
              step="1"
              value={requested}
              placeholder="не больше потолка"
              onChange={(event) => setRequested(event.target.value)}
            />
          </label>
          {error ? <p className="error">{error}</p> : null}
          {quote ? (
            <dl className="quote-grid">
              <div>
                <dt>После скидки</dt>
                <dd>{formatMoney(quote.after)} ₽</dd>
              </div>
              <div>
                <dt>Потолок бонусов</dt>
                <dd>{formatMoney(quote.cap)} ₽</dd>
              </div>
              <div>
                <dt>Баланс</dt>
                <dd>{formatMoney(quote.balance)} ₽</dd>
              </div>
              <div>
                <dt>Можно предложить</dt>
                <dd>{formatMoney(quote.spend)} ₽</dd>
              </div>
              <div>
                <dt>К оплате</dt>
                <dd>{formatMoney(quote.to_pay)} ₽</dd>
              </div>
            </dl>
          ) : null}
          <div className="modal-actions">
            <button type="button" className="secondary" onClick={onClose}>
              Закрыть
            </button>
            <button type="submit" disabled={loading}>
              {loading ? "Расчёт…" : "Рассчитать"}
            </button>
          </div>
        </form>
      </div>
    </div>
  );
}
