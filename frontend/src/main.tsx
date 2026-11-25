import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import { apiBase } from "./lib/apiBase.mjs";
import { installAndroidBridge } from "./lib/androidBridge.mjs";
import "./fonts.css";
import "./index.css";

// PWA: one service worker owns the whole origin.  Register on loopback or
// HTTPS; plain-HTTP LAN origins cannot install a service worker, but the
// manifest still allows adding the app to a home screen.
async function registerWorker(): Promise<ServiceWorkerRegistration | null> {
  if (!import.meta.env.PROD || !("serviceWorker" in navigator)) return null;
  const host = window.location.hostname;
  const secure =
    window.location.protocol === "https:" ||
    host === "localhost" ||
    host === "127.0.0.1" ||
    host === "[::1]";
  if (!secure) return null;
  // The app used to live under /v2 with its own worker there; that scope would
  // keep serving the old shell to the /v2 redirects.
  const stale = await navigator.serviceWorker.getRegistrations().catch(() => []);
  await Promise.all(
    stale
      .filter((reg) => reg.scope.endsWith("/v2/") || reg.active?.scriptURL.endsWith("/v2/sw.js"))
      .map((reg) => reg.unregister().catch(() => undefined)),
  );
  return navigator.serviceWorker.register("/sw.js", { scope: "/" }).catch(() => null);
}

async function boot(): Promise<void> {
  // In the Android shell this connects hardware media keys and the system
  // safe-area insets; in a browser it installs nothing.
  installAndroidBridge();
  await registerWorker();
  createRoot(document.getElementById("root")!).render(
    <StrictMode>
      <App />
    </StrictMode>,
  );
}

void boot();
