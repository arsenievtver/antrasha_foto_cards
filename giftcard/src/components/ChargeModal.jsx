import { useState } from "react";
import { chargeCertificate, confirmCertificateForPos, sendConfirmCode } from "../api.js";

export default function ChargeModal({ certificate, onClose, onDone }) {
  const [sum, setSum] = useState(String(certificate.amount));
  const [code, setCode] = useState("");
  const [devCode, setDevCode] = useState("");
  const [posMode, setPosMode] = useState(false);
  const [step, setStep] = useState("idle");
  const [doneText, setDoneText] = useState("Списание проведено.");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  async function sendSms() {
    setError("");
    const amount = Number(sum);
    if (!amount || amount <= 0 || amount > certificate.amount) {
      setError(`Введите сумму от 1 до ${certificate.amount}`);
      return;
    }
    setLoading(true);
    try {
      const data = await sendConfirmCode(certificate.id, amount);
      setDevCode(data.dev_confirm_code || "");
      setPosMode(Boolean(data.pos_mode));
      setStep("sent");
    } catch (err) {
      setError(err.message || "Не удалось отправить SMS");
    } finally {
      setLoading(false);
    }
  }

  async function confirmManual() {
    if (!code.trim()) return;
    setLoading(true);
    setError("");
    try {
      await chargeCertificate(certificate.id, code.trim());
      setDoneText("Списание проведено.");
      setStep("done");
    } catch (err) {
      setError(err.message || "Неверный код");
    } finally {
      setLoading(false);
    }
  }

  async function confirmPos() {
    if (!code.trim()) return;
    setLoading(true);
    setError("");
    try {
      await confirmCertificateForPos(certificate.id, code.trim());
      setDoneText("Сертификат подтверждён. Можно принять оплату на кассе.");
      setStep("done");
    } catch (err) {
      setError(err.message || "Неверный код");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="modal-backdrop" onMouseDown={onClose}>
      <div className="modal-sheet" onMouseDown={(event) => event.stopPropagation()}>
        <h2>Списать {certificate.code}</h2>
        {step === "done" ? (
          <>
            <p>{doneText}</p>
            <div className="modal-actions">
              <button type="button" onClick={onDone}>
                Закрыть
              </button>
            </div>
          </>
        ) : (
          <div className="form-stack">
            <label>
              Сумма списания
              <input
                type="number"
                min="1"
                max={certificate.amount}
                value={sum}
                disabled={step !== "idle"}
                onChange={(event) => setSum(event.target.value)}
              />
              <span className="field-hint">Максимум: {certificate.amount}</span>
            </label>
            {step === "sent" ? (
              <label>
                Код из SMS
                <input value={code} onChange={(event) => setCode(event.target.value)} inputMode="numeric" />
                {devCode ? <span className="field-hint">Локально SMS не уходит. Код: {devCode}</span> : null}
              </label>
            ) : null}
            {error ? <p className="error">{error}</p> : null}
            <div className="modal-actions">
              <button type="button" className="secondary" onClick={onClose}>
                Отмена
              </button>
              {step === "idle" ? (
                <button type="button" disabled={loading} onClick={sendSms}>
                  {loading ? "Отправка…" : "Отправить SMS"}
                </button>
              ) : posMode ? (
                <>
                  <button type="button" className="secondary" disabled={loading} onClick={confirmManual}>
                    {loading ? "Проверка…" : "Списать вручную"}
                  </button>
                  {certificate.kind === "paid" ? (
                    <button type="button" disabled={loading} onClick={confirmPos}>
                      {loading ? "Проверка…" : "Для оплаты на кассе"}
                    </button>
                  ) : null}
                </>
              ) : (
                <button type="button" disabled={loading} onClick={confirmManual}>
                  {loading ? "Проверка…" : "Списать"}
                </button>
              )}
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
