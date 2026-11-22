/** Keep a number inside a range (chapter numbers, settings values). */
export function clamp(value: number, min: number, max: number) {
  return Math.min(max, Math.max(min, value));
}
