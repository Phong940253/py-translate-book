/**
 * What a reader can change about the page, and where it is remembered.
 *
 * Kept out of `ReaderPage.tsx` so the settings panel can be a component of its
 * own without importing the page it is part of.
 */

import { t } from "../../lib/i18n";
import { normalizeFamily } from "./fonts.mjs";

export type ReaderSettings = {
  size: number;
  lh: number;
  width: number;
  margin: number;
  /** Paragraph gap in line-height units, and first-line indent in em. */
  gap: number;
  indent: number;
  ls: number;
  align: "left" | "justify";
  /** One of FONT_STACKS keys (serif, sans, georgia, palatino, times, system). */
  family: string;
  breakWords: boolean;
  overrideFont: boolean;
  pageTheme: "app" | "light" | "sepia" | "dark" | "black" | "custom" | "deep-yellow";
  customBg: string;
  customFg: string;
  mode: "scroll" | "page";
  columns: 1 | 2;
  /** Darken a light page between these hours ("22-6", "19-7"); "off" keeps the
   *  chosen page colour. Never overrides a page that is already dark. */
  autoNight: "off" | "22-6" | "19-7";
  /** Warm overlay strength, 0…1: the honest version of a blue-light filter. */
  warm: number;
};

export const SETTINGS_KEY = "v2.reader.settings";
export const defaultSettings: ReaderSettings = {
  size: 19,
  lh: 1.78,
  width: 760,
  margin: 24,
  gap: 0.75,
  indent: 0,
  ls: 0,
  align: "left",
  family: "literata",
  breakWords: false,
  overrideFont: false,
  pageTheme: "app",
  customBg: "#f7f3e8",
  customFg: "#312b22",
  mode: "scroll",
  columns: 1,
  autoNight: "off",
  warm: 0,
};

export function loadSettings(): ReaderSettings {
  try {
    const raw = localStorage.getItem(SETTINGS_KEY);
    if (!raw) return defaultSettings;
    const parsed = JSON.parse(raw) as Partial<ReaderSettings>;
    // A stored family from an older build (or a hand-edited value) must not
    // reach the iframe as an empty font-family list.
    return { ...defaultSettings, ...parsed, family: normalizeFamily(parsed.family) };
  } catch {
    return defaultSettings;
  }
}

/** One page colour preset, as the settings panel shows it. */
export type ThemePreset = { id: ReaderSettings["pageTheme"]; label: string; swatch: string; bg?: string; fg?: string };

export const pageThemes: ThemePreset[] = [
  { id: "app", label: "Theo WebUI", swatch: "bg-gradient-to-br from-[#151a22] to-[#f3f5f8]" },
  { id: "light", label: t("Sáng"), swatch: "bg-[#f5f6fa]", bg: "#f5f6fa", fg: "#202633" },
  { id: "sepia", label: "Sepia", swatch: "bg-[#f3ead9]", bg: "#f3ead9", fg: "#3d3225" },
  { id: "dark", label: t("Tối"), swatch: "bg-[#151a22]", bg: "#151a22", fg: "#e7e9ee" },
  { id: "black", label: t("Đen"), swatch: "bg-black", bg: "#000000", fg: "#d8d8d8" },
  { id: "deep-yellow", label: t("Đậm vàng"), swatch: "bg-[#FFB300]", bg: "#FFB300", fg: "#000000" },
  { id: "custom", label: t("Tùy chỉnh"), swatch: "bg-gradient-to-br from-amber-200 to-sky-300" },
];
