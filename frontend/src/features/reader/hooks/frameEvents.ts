/**
 * Listen inside the chapter's iframe.
 *
 * The text lives in its own document, and events do not cross that border: a
 * listener on the page never hears the reader scrolling or tapping the book.
 * Capture, because paged mode scrolls an element and `scroll` does not bubble.
 */
export function onFrameEvents(
  frame: HTMLIFrameElement | null,
  events: readonly string[],
  handler: () => void,
): () => void {
  const win = frame?.contentWindow;
  if (!win) return () => undefined;
  for (const name of events) win.addEventListener(name, handler, { passive: true, capture: true });
  return () => {
    for (const name of events) win.removeEventListener(name, handler, { capture: true });
  };
}
