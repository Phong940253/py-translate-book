import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import { setApiBase } from "./lib/apiBase.mjs";
import "./fonts.css";
import "./index.css";

// The Android build serves this bundle from https://localhost while Flask
// lives on the LAN, so a build can name the server it talks to. Undefined in
// the browser build, which keeps every request same-origin.
setApiBase(import.meta.env.VITE_SERVER_URL || "");

createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);

// PWA: one service worker owns the whole origin.  Register on loopback or
// HTTPS; plain-HTTP LAN origins cannot install a service worker, but the
// manifest still allows adding the app to a home screen.
if (import.meta.env.PROD && "serviceWorker" in navigator) {
  const host = window.location.hostname;
  const secure = window.location.protocol === "https:" || host === "localhost" || host === "127.0.0.1" || host === "[::1]";
  if (secure) {
    window.addEventListener("load", () => {
      // The app used to live under /v2 with its own worker there; that scope
      // would keep serving the old shell to the /v2 redirects.
      navigator.serviceWorker
        .getRegistrations()
        .then((regs) => Promise.all(
          regs
            .filter((reg) => reg.scope.endsWith("/v2/") || reg.active?.scriptURL.endsWith("/v2/sw.js"))
            .map((reg) => reg.unregister()),
        ))
        .catch(() => undefined)
        .then(() => navigator.serviceWorker.register("/sw.js", { scope: "/" }))
        .catch(() => undefined);
    });
  }
}
