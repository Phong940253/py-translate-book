import type { ReaderState } from "../../../lib/api";

type Pos = NonNullable<ReaderState["pos"]>;
export function restorePlan(pos: Pos | null | undefined): {
  ch: number;
  item: number | null;
  part: number;
  speak: boolean;
  sc: number | null;
} | null;
export function positionToSave(input: {
  known: Pos | null | undefined;
  chapter: number;
  total: number;
  sc: number;
  settled: boolean;
  spokenItem: number | null;
  spokenPart: number;
  listening: boolean;
  itemInView: number | null;
}): Pos;
