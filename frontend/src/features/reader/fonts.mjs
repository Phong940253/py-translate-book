/**
 * The reading faces the reader offers, and the stacks that implement them.
 *
 * Two of them are shipped with the app (`src/fonts.css`): Literata, a serif cut
 * for long-form reading, and Be Vietnam Pro, drawn for Vietnamese. The rest are
 * system stacks, so a phone still gets a choice without downloading anything.
 *
 * Plain JS on purpose: the settings panel and the unit tests both import it, and
 * it must never depend on React.
 */

/** @type {Record<string, string>} */
export const FONT_STACKS = {
  serif:
    '"Literata", "Cambria", "Palatino Linotype", "Noto Serif", Georgia, serif',
  sans:
    '"Be Vietnam Pro", "Inter", ui-sans-serif, system-ui, -apple-system, "Segoe UI", sans-serif',
  georgia: 'Georgia, "Times New Roman", serif',
  palatino: '"Palatino Linotype", "Book Antiqua", Palatino, Georgia, serif',
  times: '"Times New Roman", Times, "Liberation Serif", serif',
  system: 'ui-sans-serif, system-ui, -apple-system, "Segoe UI", Roboto, sans-serif',
};

export const DEFAULT_FAMILY = "serif";

/**
 * Label + sample for the picker. The sample carries Vietnamese diacritics on
 * purpose: a face without `ế ộ ữ` makes the fallback obvious before you read a
 * whole chapter in it.
 *
 * @type {{ id: string, label: string, sample: string, bundled: boolean }[]}
 */
export const FONT_CHOICES = [
  { id: "serif", label: "Literata", sample: "Ếộữ", bundled: true },
  { id: "sans", label: "Be Vietnam Pro", sample: "Ếộữ", bundled: true },
  { id: "georgia", label: "Georgia", sample: "Ếộữ", bundled: false },
  { id: "palatino", label: "Palatino", sample: "Ếộữ", bundled: false },
  { id: "times", label: "Times", sample: "Ếộữ", bundled: false },
  { id: "system", label: "Hệ thống", sample: "Ếộữ", bundled: false },
];

/**
 * @param {unknown} value
 * @returns {string} one of the ids above
 */
export function normalizeFamily(value) {
  return typeof value === "string" && Object.hasOwn(FONT_STACKS, value)
    ? value
    : DEFAULT_FAMILY;
}

/**
 * @param {unknown} value
 * @returns {string} a CSS font-family list for the iframe
 */
export function fontStack(value) {
  return FONT_STACKS[normalizeFamily(value)];
}
