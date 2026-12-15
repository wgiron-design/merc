import React, { useEffect, useState } from "react";
import { Eye, EyeOff, Lock, ShieldCheck, User } from "lucide-react";
import { apiFetch } from "../api/client";
import { useMercStore } from "../store/useMercStore";
import type { MercUser } from "../types/merc";

interface LoginScreenProps {
  onAuthenticated: () => void;
}

export const LoginScreen: React.FC<LoginScreenProps> = ({ onAuthenticated }) => {
  const store = useMercStore();
  const [username, setUsername] = useState("");
  const [password, setPassword] = useState("");
  const [showPassword, setShowPassword] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [slowNotice, setSlowNotice] = useState(false);
  const [errorMsg, setErrorMsg] = useState<string | null>(null);

  useEffect(() => {
    if (!submitting) {
      setSlowNotice(false);
      return;
    }
    const timer = setTimeout(() => setSlowNotice(true), 4000);
    return () => clearTimeout(timer);
  }, [submitting]);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    const cleanUser = username.trim();
    if (!cleanUser || !password) {
      setErrorMsg("Ingrese usuario y contraseña para continuar.");
      return;
    }
    setErrorMsg(null);
    setSubmitting(true);
    try {
      const res = await apiFetch<{ access_token: string; token_type: string; user: MercUser }>("/api/auth/login", {
        method: "POST",
        body: JSON.stringify({ username: cleanUser, password }),
      });
      store.setAuth(res.access_token, res.user);
      onAuthenticated();
      store.showToast(`Sesión iniciada: ${res.user.username} (${res.user.rol})`, "ok");
    } catch (err: any) {
      setErrorMsg(err?.message || "No fue posible autenticar las credenciales.");
    } finally {
      setSubmitting(false);
    }
  };

  const isDark = store.theme === "dark";

  return (
    <div
      className={`min-h-screen flex items-center justify-center p-4 relative ${
        isDark
          ? "bg-slate-950 text-slate-100"
          : "bg-slate-100 text-slate-900"
      }`}
    >
      <button
        type="button"
        onClick={() => store.setTheme(isDark ? "light" : "dark")}
        className={`fixed top-4 right-4 px-3 py-1.5 rounded-lg border text-xs font-semibold transition ${
          isDark
            ? "border-slate-700 bg-slate-900 text-slate-200 hover:border-sky-500"
            : "border-slate-300 bg-white text-slate-700 hover:border-sky-500 shadow-sm"
        }`}
      >
        {isDark ? "🌙 Oscuro" : "☀️ Claro"}
      </button>

      <div className="merc-panel w-full max-w-md p-7 shadow-2xl border-t-4 border-t-sky-500 space-y-6">
        <div className="text-center space-y-2">
          <div className="mx-auto w-12 h-12 rounded-2xl bg-sky-500/15 border border-sky-500/40 flex items-center justify-center text-sky-400">
            <ShieldCheck className="w-6 h-6" />
          </div>
          <h1 className="text-3xl font-black tracking-wider">MERC</h1>
          <p className={`text-xs ${isDark ? "text-slate-400" : "text-slate-600"}`}>
            Acceso Restringido · Plataforma SIG Multi-Amenaza
          </p>
        </div>

        <form onSubmit={handleSubmit} className="space-y-4" noValidate>
          <div className="space-y-1.5">
            <label htmlFor="merc-login-username" className="block text-xs font-bold">
              Usuario
            </label>
            <div className="relative">
              <User
                className={`w-4 h-4 absolute left-3 top-1/2 -translate-y-1/2 ${
                  isDark ? "text-slate-400" : "text-slate-500"
                }`}
              />
              <input
                id="merc-login-username"
                name="username"
                type="text"
                autoComplete="username"
                autoFocus
                required
                disabled={submitting}
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                placeholder="Ingrese su usuario"
                className={`w-full pl-9 pr-3 py-2.5 rounded-lg border text-sm focus:outline-none focus:ring-2 focus:ring-sky-500 ${
                  isDark
                    ? "border-slate-700 bg-slate-900 text-slate-100 placeholder-slate-500"
                    : "border-slate-300 bg-white text-slate-900 placeholder-slate-400"
                }`}
              />
            </div>
          </div>

          <div className="space-y-1.5">
            <label htmlFor="merc-login-password" className="block text-xs font-bold">
              Contraseña
            </label>
            <div className="relative">
              <Lock
                className={`w-4 h-4 absolute left-3 top-1/2 -translate-y-1/2 ${
                  isDark ? "text-slate-400" : "text-slate-500"
                }`}
              />
              <input
                id="merc-login-password"
                name="password"
                type={showPassword ? "text" : "password"}
                autoComplete="current-password"
                required
                disabled={submitting}
                value={password}
                onChange={(e) => setPassword(e.target.value)}
                placeholder="Ingrese su contraseña"
                className={`w-full pl-9 pr-10 py-2.5 rounded-lg border text-sm focus:outline-none focus:ring-2 focus:ring-sky-500 ${
                  isDark
                    ? "border-slate-700 bg-slate-900 text-slate-100 placeholder-slate-500"
                    : "border-slate-300 bg-white text-slate-900 placeholder-slate-400"
                }`}
              />
              <button
                type="button"
                tabIndex={-1}
                onClick={() => setShowPassword((prev) => !prev)}
                aria-label={showPassword ? "Ocultar contraseña" : "Ver contraseña"}
                className={`absolute right-2.5 top-1/2 -translate-y-1/2 p-1 rounded ${
                  isDark ? "text-slate-400 hover:text-slate-200" : "text-slate-500 hover:text-slate-800"
                }`}
              >
                {showPassword ? <EyeOff className="w-4 h-4" /> : <Eye className="w-4 h-4" />}
              </button>
            </div>
          </div>

          {errorMsg && (
            <div
              role="alert"
              className="p-2.5 rounded-lg border border-rose-500/50 bg-rose-500/15 text-rose-300 text-xs font-semibold"
            >
              {errorMsg}
            </div>
          )}

          {slowNotice && !errorMsg && (
            <div className="p-2 rounded-lg border border-sky-500/40 bg-sky-500/10 text-sky-300 text-xs">
              Conectando con el servidor seguro...
            </div>
          )}

          <button
            type="submit"
            disabled={submitting}
            className="w-full py-2.5 px-4 rounded-lg font-extrabold text-sm bg-sky-500 text-slate-950 hover:bg-sky-400 disabled:opacity-60 disabled:cursor-not-allowed transition cursor-pointer"
          >
            {submitting ? "Verificando credenciales..." : "Ingresar"}
          </button>
        </form>

        <div className={`pt-3 border-t text-center text-[11px] ${isDark ? "border-slate-800 text-slate-500" : "border-slate-200 text-slate-500"}`}>
          Acceso autenticado · Bitácora PostgreSQL
        </div>
      </div>
    </div>
  );
};
