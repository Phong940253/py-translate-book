import { translateVi } from "./copy";
import { readLocale } from "./language";

/**
 * Translate one UI string.
 *
 * The copies in this app are written in Vietnamese first — every literal in a
 * component is the Vietnamese wording, and the English dictionary in
 * `copy.ts` maps it. `t()` is the single entry point for that mapping, so the
 * English locale no longer needs the DOM walker that used to rewrite text
 * nodes after the fact (`RouteTranslation`): that observer re-translated every
 * React update, fought the renderer for the same text nodes, and still missed
 * anything rendered later.
 *
 * `{name}` placeholders are filled from `vars` after translation, which keeps
 * the dictionary entries free of per-call values:
 *
 *     t("Chương {n}/{total}", { n: 3, total: 10 })
 *
 * Language switching reloads the page (`LanguageProvider`), so reading the
 * locale on each call is enough — no context subscription needed.
 */
export function t(value: string, vars?: Record<string, string | number>): string {
  let text = readLocale() === "en" ? translateVi(value) : value;
  if (vars) {
    text = text.replace(/\{(\w+)\}/g, (match, name: string) =>
      vars[name] === undefined ? match : String(vars[name]),
    );
  }
  return text;
}

/** Same as `t`, but for a value that may be null/undefined (renders ""). */
export function tOr(value: string | null | undefined, fallback = ""): string {
  return value ? t(value) : fallback;
}
