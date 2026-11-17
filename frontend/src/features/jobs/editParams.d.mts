// Typings for editParams.mjs (plain JS so node:test can import it).

export type EditableJobParams = Record<string, unknown>;

export const EDITABLE_KEYS: string[];

export function pickEditableParams(params: EditableJobParams | null | undefined): EditableJobParams;
