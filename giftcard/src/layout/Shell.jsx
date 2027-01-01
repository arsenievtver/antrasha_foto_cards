import { NavLink, Outlet, useNavigate } from "react-router-dom";
import { clearSession } from "../api.js";

export default function Shell() {
  const nav = useNavigate();

  function logout() {
    clearSession();
    nav("/login", { replace: true });
  }

  return (
    <div className="desk-shell">
      <header className="desk-header">
        <div className="desk-brand">
          <h1>ANTRASHA</h1>
          <nav className="desk-tabs">
            <NavLink to="/" end className={({ isActive }) => (isActive ? "desk-tab active" : "desk-tab")}>
              Сертификаты
            </NavLink>
            <NavLink
              to="/bonuses"
              className={({ isActive }) => (isActive ? "desk-tab active" : "desk-tab")}
            >
              Бонусы
            </NavLink>
          </nav>
        </div>
        <div className="desk-header-actions">
          <button type="button" className="secondary" onClick={logout}>
            Выйти
          </button>
        </div>
      </header>
      <main className="desk-main">
        <Outlet />
      </main>
    </div>
  );
}
