import React, { useEffect, useRef, useState } from "react";
import { apiFetch } from "./api/client";
import { BrujulaWorkspace } from "./components/BrujulaWorkspace";
import { DeltaWorkspace } from "./components/DeltaWorkspace";
import { EscudoWorkspace } from "./components/EscudoWorkspace";
import { LoginScreen } from "./components/LoginScreen";
import { MercLoader } from "./components/MercLoader";
import { RadarWorkspace } from "./components/RadarWorkspace";
import { ImporterModal, SecurityRbacModal } from "./components/SecurityImporterModals";
import { ShellHeader } from "./components/ShellHeader";
import { useMercStore } from "./store/useMercStore";
import type { MercUser } from "./types/merc";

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
  const [authVerified, setAuthVerified] = useState(false);
  const [verifying, setVerifying] = useState<boolean>(() => Boolean(store.token && !isJwtExpired(store.token)));
  const verifiedTokenRef = useRef<string | null>(null);

  useEffect(() => {
    document.documentElement.classList.toggle("dark", store.theme === "dark");
    document.documentElement.classList.toggle("light", store.theme === "light");
  }, [store.theme]);

  useEffect(() => {
    const token = store.token;
    if (!token || isJwtExpired(token)) {
      verifiedTokenRef.current = null;
      if (token) {
        store.logout();
      }
      setAuthVerified(false);
      setVerifying(false);
      setSecOpen(false);
      setImpOpen(false);
      return;
    }

    if (verifiedTokenRef.current === token && store.user) {
      setAuthVerified(true);
      setVerifying(false);
      return;
    }

    let cancelled = false;
    setVerifying(true);
    apiFetch<{ user: MercUser }>("/api/auth/me")
      .then((res) => {
        if (cancelled) return;
        verifiedTokenRef.current = token;
        store.setAuth(token, res.user);
        setAuthVerified(true);
      })
      .catch(() => {
        if (cancelled) return;
        verifiedTokenRef.current = null;
        store.logout();
        setAuthVerified(false);
      })
      .finally(() => {
        if (!cancelled) {
          setVerifying(false);
        }
      });

    return () => {
      cancelled = true;
    };
  }, [store.token]);

  const toastNode = store.toast && (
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
  );

  if (verifying) {
    return (
      <div className="min-h-screen p-4 flex items-center justify-center">
        <div className="w-full max-w-md">
          <MercLoader
            variant="panel"
            phase="NEUTRAL"
            title="MERC"
            label="Verificando sesión segura..."
          />
        </div>
        {toastNode}
      </div>
    );
  }

  if (!store.token || !store.user || !authVerified) {
    return (
      <>
        <LoginScreen
          onAuthenticated={() => {
            verifiedTokenRef.current = useMercStore.getState().token;
            setAuthVerified(true);
          }}
        />
        {toastNode}
      </>
    );
  }

  return (
    <div className="min-h-screen p-3 md:p-4 space-y-3">
      <ShellHeader onOpenSecurityModal={() => setSecOpen(true)} onOpenImporterModal={() => setImpOpen(true)} />
      {store.activePhase === "DELTA" ? (
        <DeltaWorkspace />
      ) : store.activePhase === "BRUJULA" ? (
        <BrujulaWorkspace />
      ) : store.activePhase === "ESCUDO" ? (
        <EscudoWorkspace />
      ) : (
        <RadarWorkspace />
      )}

      {secOpen && <SecurityRbacModal onClose={() => setSecOpen(false)} />}
      {impOpen && <ImporterModal onClose={() => setImpOpen(false)} />}
      {toastNode}
    </div>
  );
}

export default App;
