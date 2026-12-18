import { useEffect, useState, type FormEvent } from "react";
import { createRoot } from "react-dom/client";
import { ownedCompanies, signIn, signOut, type Company } from "./api";
import { Dashboard } from "./Dashboard";
import "./style.css";

function Brand() {
  return (
    <div className="brand">
      <svg viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.6" aria-hidden="true">
        <path d="M2 5l7-3 6 3 7-3v17l-7 3-6-3-7 3z M9 2v17 M15 5v17" />
      </svg>
      PositionTracker
    </div>
  );
}

function Introduction() {
  return (
    <aside>
      <Brand />
      <h2>Где вас находят<br />на карте?</h2>
      <p>Проверяйте позиции филиалов в разных точках города по каждому поисковому запросу.</p>
      <svg className="map" viewBox="0 0 470 200" aria-hidden="true">
        <path stroke="#64b4bc" strokeWidth="25" opacity=".4" fill="none"
          d="M-20 130C100 150 140 70 260 95S450 38 500 25" />
        <g stroke="#c1f3df" strokeWidth="3" opacity=".16" fill="none">
          <ellipse cx="235" cy="106" rx="150" ry="76" />
          <path d="M-10 20L333 68 418 220M0 65L120 81 210 8 484 162M0 110L470 185M14 180L165 155 304 6M40 210L66 0M133 210L125 0M196 210L288 0M335 215L450 0M393 210L370 0M-10 176L186 62 282 163 480 126" />
        </g>
        {[7, 4, 3, 5, 8, 2, 1, 4, 6, 9, 2, 5].map((rank, index) => (
          <g key={index} transform={`rotate(-9 235 105) translate(${105 + index % 4 * 87} ${46 + Math.floor(index / 4) * 54})`}>
            <circle r="16" stroke="white" strokeWidth="2" fill={rank <= 3 ? "#008974" : "#ffcd58"} />
            <text textAnchor="middle" y="5" fill={rank <= 3 ? "white" : "#41300b"}>{rank}</text>
          </g>
        ))}
      </svg>
    </aside>
  );
}

function Login({ onLogin }: { onLogin: (token: string) => void }) {
  const [pending, setPending] = useState(false);
  const [error, setError] = useState("");

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending) return;
    const form = event.currentTarget;
    const fields = new FormData(form);
    setPending(true);
    setError("");
    try {
      const token = await signIn(fields);
      if (token) return onLogin(token);
      setError("Неверный логин или пароль.");
    } catch {
      setError("Не удалось войти. Повторите попытку.");
    }
    const password = form.elements.namedItem("password");
    if (password instanceof HTMLInputElement) {
      password.value = "";
      password.focus();
    }
    setPending(false);
  }

  return (
    <form onSubmit={submit} method="post">
      <h1>Вход в кабинет</h1>
      <p>Войдите с учётной записью владельца компании.</p>
      <label>Логин<input name="username" autoComplete="username" required /></label>
      <label>Пароль<input type="password" name="password" autoComplete="current-password" required /></label>
      {error && <p role="alert">{error}</p>}
      <button disabled={pending}>{pending ? "Входим…" : "Войти"} <span aria-hidden="true">→</span></button>
    </form>
  );
}

function Companies({ companies }: { companies: Company[] }) {
  if (!companies.length) return <h1>Для мониторинга нужны права владельца</h1>;
  if (new URLSearchParams(location.search).has("company_id")) {
    return <>
      <h1>Компания недоступна</h1>
      <p>Проверьте ссылку или выберите доступную компанию.</p>
      <a href="/monitoring/">К моим компаниям</a>
    </>;
  }
  return <>
    <h1>Выберите компанию</h1>
    <ul>{companies.map(company => (
      <li key={company.id}>
        <a href={`/monitoring/?company_id=${company.id}`}>{company.name} <span aria-hidden="true">→</span></a>
      </li>
    ))}</ul>
  </>;
}

function App() {
  const [companies, setCompanies] = useState<Company[] | null>();
  const [token, setToken] = useState<string>();
  const [error, setError] = useState("");
  const [leaving, setLeaving] = useState(false);

  async function restore(newToken?: string) {
    setCompanies(undefined);
    setToken(newToken);
    setError("");
    try {
      setCompanies(await ownedCompanies());
    } catch {
      setError("Не удалось загрузить компании.");
    }
  }

  useEffect(() => {
    void restore();
    function onReturn(event: PageTransitionEvent) {
      if (event.persisted) void restore();
    }
    function onLeave() {
      setCompanies(undefined);
    }
    window.addEventListener("pagehide", onLeave);
    window.addEventListener("pageshow", onReturn);
    return () => {
      window.removeEventListener("pagehide", onLeave);
      window.removeEventListener("pageshow", onReturn);
    };
  }, []);

  async function logout() {
    setLeaving(true);
    setError("");
    try {
      await signOut(token);
      location.replace("/monitoring/");
    } catch {
      setToken(undefined);
      setError("Не удалось выйти. Попробуйте ещё раз.");
      setLeaving(false);
    }
  }

  const requested = new URLSearchParams(location.search).get("company_id");
  const selected = requested === null
    ? companies?.length === 1 ? companies[0] : undefined
    : companies?.find(company => String(company.id) === requested);
  const exit = <button onClick={logout} disabled={leaving}>{leaving ? "Выходим…" : "Выйти"}</button>;
  if (selected) {
    return (
      <main className="dashboard">
        <header>
          <div className="bar">
            <Brand />
            {companies && companies.length > 1 && <a href="/monitoring/">Сменить компанию</a>}
            {exit}
          </div>
        </header>
        {error && <p role="alert">{error}</p>}
        {!leaving && <Dashboard key={selected.id} company={selected} token={token} />}
      </main>
    );
  }

  return (
    <main>
      <Introduction />
      <section>
        <small>Кабинет владельца</small>
        {companies === null ? <Login onLogin={restore} /> : companies ? <>
          <Companies companies={companies} />
          {error && <p role="alert">{error}</p>}
          {exit}
        </> : error ? <>
          <p role="alert">{error}</p>
          <button onClick={() => restore()}>Повторить</button>
        </> : <p role="status">Загружаем компании…</p>}
      </section>
    </main>
  );
}

createRoot(document.getElementById("root")!).render(<App />);
