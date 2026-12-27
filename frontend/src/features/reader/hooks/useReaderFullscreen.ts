/**
 * Fullscreen for the reader, in the browser and in the Android shell.
 *
 * Android's WebView has no Fullscreen API: the bridge hides the system bars
 * instead and keeps no state the page could read back, so it is tracked here.
 */
import { useCallback, useEffect, useRef, useState } from "react";
import { applyFullscreen } from "../../../lib/androidBridge.mjs";

export function useReaderFullscreen() {
  const [fullscreen, setFullscreen] = useState(() => Boolean(document.fullscreenElement));
  const activeRef = useRef(fullscreen);
  activeRef.current = fullscreen;

  const toggleFullscreen = useCallback(() => {
    const next = !activeRef.current;
    setFullscreen(next);
    // Requests it exactly once: asking again while the first request is pending
    // is refused, and that refusal used to flip the button back.
    applyFullscreen(document.documentElement, next);
  }, []);

  useEffect(() => {
    // `fullscreenerror`: the browser refused (no gesture, or blocked).
    const update = () => setFullscreen(Boolean(document.fullscreenElement));
    document.addEventListener("fullscreenchange", update);
    document.addEventListener("fullscreenerror", update);
    return () => {
      document.removeEventListener("fullscreenchange", update);
      document.removeEventListener("fullscreenerror", update);
      // The button lives in the reader; leaving it behind stranded the rest of
      // the app without the system bars and without a way to get them back.
      if (activeRef.current) applyFullscreen(document.documentElement, false);
    };
  }, []);

  return { fullscreen, toggleFullscreen };
}
