import { useState } from "react";
import { Navigate, useNavigate } from "react-router-dom";
import {
  hasValidSession,
  hasWorkAccess,
  loginSuperuser,
  loginWorker,
  setSession,
  workHomePath,
} from "../api.js";
import {
  formatPhoneMask,
  formatPinMask,
  normalizePhoneRu,
  pinDigits,
} from "../utils/masks.js";

export default function Login() {
  const nav = useNavigate();
  const [mode, setMode] = useState("worker");
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [phone, setPhone] = useState("");
  const [pin, setPin] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  if (hasValidSession() && hasWorkAccess()) {
    return <Navigate to={workHomePath()} replace />;
  }

  async function onSubmit(e) {
    e.preventDefault();
    setError("");
    setLoading(true);
    try {
      if (mode === "superuser") {
        const data = await loginSuperuser(username.trim(), password);
        setSession(data.access_token, data.role, data.permissions);
      } else {
        const norm = normalizePhoneRu(phone);
        const p = pinDigits(pin);
        if (!norm) {
          setError("Укажите корректный номер телефона");
          setLoading(false);
          return;
        }
        if (p.length !== 6) {
          setError("PIN — 6 цифр");
          setLoading(false);
          return;
        }
        const data = await loginWorker(norm, p);
        setSession(data.access_token, data.role, data.permissions);
      }
      nav(workHomePath(), { replace: true });
    } catch (err) {
      setError(err.message || "Ошибка входа");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div className="login-wrap">
      <div className="login-card">
        <h1>Рабочее</h1>
        <p className="lead">Магазин, закупки и аутлет</p>
        <div className="login-modes">
          <button
            type="button"
            className={mode === "worker" ? "sd-tabs__btn is-active" : "sd-tabs__btn"}
            onClick={() => setMode("worker")}
          >
            Сотрудник
          </button>
          <button
            type="button"
            className={mode === "superuser" ? "sd-tabs__btn is-active" : "sd-tabs__btn"}
            onClick={() => setMode("superuser")}
          >
            Владелец
          </button>
        </div>
        <form className="form-stack" onSubmit={onSubmit}>
          {mode === "superuser" ? (
            <>
              <label>
                Логин
                <input
                  autoComplete="username"
                  value={username}
                  onChange={(e) => setUsername(e.target.value)}
                  required
                />
              </label>
              <label>
                Пароль
                <input
                  type="password"
                  autoComplete="current-password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  required
                />
              </label>
            </>
          ) : (
            <>
              <label>
                Телефон
                <input
                  inputMode="tel"
                  autoComplete="tel"
                  placeholder="+7 (999) 123-45-67"
                  value={phone}
                  onChange={(e) => setPhone(formatPhoneMask(e.target.value))}
                  required
                />
              </label>
              <label>
                PIN (6 цифр)
                <input
                  inputMode="numeric"
                  autoComplete="current-password"
                  placeholder="•••-•••"
                  value={pin}
                  onChange={(e) => setPin(formatPinMask(e.target.value))}
                  required
                />
              </label>
            </>
          )}
          {error ? <p className="error">{error}</p> : null}
          <button type="submit" disabled={loading}>
            {loading ? "…" : "Войти"}
          </button>
        </form>
      </div>
    </div>
  );
}
