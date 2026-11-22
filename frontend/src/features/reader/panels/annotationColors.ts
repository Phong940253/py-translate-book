/** The four highlight colours, in the palette the reader had before the rewrite
 *  (yellow `rgb(255 214 91 / .55)` and friends) — Tailwind's 400 shades are
 *  brighter and were rejected on a dark page. */
import type { Annotation } from "../../../lib/api";
import { t } from "../../../lib/i18n";

export const annotationColors: Array<{ id: Annotation["color"]; label: string; className: string }> = [
  { id: "yellow", label: t("Vàng"), className: "bg-yellow-400" },
  { id: "green", label: t("Xanh lá"), className: "bg-ok" },
  { id: "blue", label: t("Xanh dương"), className: "bg-info" },
  { id: "pink", label: t("Hồng"), className: "bg-pink-400" },
];
