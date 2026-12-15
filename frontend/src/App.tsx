import React, { useEffect, useState } from "react";
import { apiFetch } from "./api/client";
import { BrujulaWorkspace } from "./components/BrujulaWorkspace";
import { DeltaWorkspace } from "./components/DeltaWorkspace";
import { EscudoWorkspace } from "./components/EscudoWorkspace";
import { MercLoader } from "./components/MercLoader";
import { RadarWorkspace } from "./components/RadarWorkspace";
import { ImporterModal, SecurityRbacModal } from "./components/SecurityImporterModals";
import { ShellHeader } from "./components/ShellHeader";
import { useMercStore } from "./store/useMercStore";

function isJwtExpired(token: string): boolean {
  try {
    const parts = token.split(".");
    if (parts.length !== 3) return true;
    const base64 = parts[1].replace(/-/g, "+").replace(/_/g, "/");
    const payload = JSON.parse(atob(base64)) as { exp?: number };
    return typeof payload.exp !== "number" || payload.exp * 1000 <= Date.now() + 5000;
  } catch {
    return true;
  }
}

export function App() {
  const store = useMercStore();
  const [secOpen, setSecOpen] = useState(false);
  const [impOpen, setImpOpen] = useState(false);

  // Sync root theme class & auto-initialize demo JWT if missing or expired
  useEffect(() => {
    document.documentElement.classList.toggle("dark", store.theme === "dark");
    document.documentElement.classList.toggle("light", store.theme === "light");
  }, [store.theme]);

  useEffect(() => {
    if (store.token && !isJwtExpired(store.token)) return;
    if (store.token) {
      store.setAuth(null, null);
    }
    apiFetch<{ access_token: string; user: any }>("/api/auth/demo-switch", {
      method: "POST",
      body: JSON.stringify({ username: store.user?.username || "analista.mides" }),
    })
      .then((res) => store.setAuth(res.access_token, res.user))
      .catch(() => {});
  }, [store.token]);

  return (
    <div className="min-h-screen p-3 md:p-4 space-y-3">
      <ShellHeader onOpenSecurityModal={() => setSecOpen(true)} onOpenImporterModal={() => setImpOpen(true)} />
      {store.token ? (
        store.activePhase === "DELTA" ? (
          <DeltaWorkspace />
        ) : store.activePhase === "BRUJULA" ? (
          <BrujulaWorkspace />
        ) : store.activePhase === "ESCUDO" ? (
          <EscudoWorkspace />
        ) : (
          <RadarWorkspace />
        )
      ) : (
        <MercLoader
          variant="panel"
          phase="NEUTRAL"
          title="Iniciando sesión segura MERC V1.1"
          label="Autenticando credenciales JWT contra FastAPI..."
        />
      )}

      {secOpen && <SecurityRbacModal onClose={() => setSecOpen(false)} />}
      {impOpen && <ImporterModal onClose={() => setImpOpen(false)} />}

      {store.toast && (
        <div
          className={`fixed bottom-4 right-4 z-50 px-4 py-2.5 rounded-xl border text-xs font-bold shadow-xl ${
            store.toast.kind === "error"
              ? "border-rose-500 bg-rose-950 text-rose-100"
              : store.toast.kind === "warn"
              ? "border-amber-500 bg-amber-950 text-amber-100"
              : "border-sky-500 bg-slate-900 text-slate-100"
          }`}
        >
          {store.toast.text}
        </div>
      )}
    </div>
  );
}

export default App;
