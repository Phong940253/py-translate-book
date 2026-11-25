import { Navigate, useLocation } from "react-router-dom";

import { needsServer } from "../../lib/apiBase.mjs";

/**
 * Native builds have no same-origin server behind them, so the very first
 * launch has to be pointed at the computer running the app. Sending the user
 * to Settings is friendlier than a page full of failed requests.
 */
export function ServerGate() {
  const { pathname } = useLocation();
  if (!needsServer() || pathname === "/settings") return null;
  return <Navigate to="/settings" replace />;
}
