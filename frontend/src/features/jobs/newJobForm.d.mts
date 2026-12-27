export const PER_BOOK: Record<string, string | boolean>;
export function derivedOutput(input: string): string;
export function seedForm<T extends object>(
  initial: T,
  remembered: Partial<T> | null | undefined,
  query?: { input?: string; output?: string; from?: string },
): T;
export function changeBook<T extends { input: string; output: string }>(
  form: T,
  input: string,
  remembered: Partial<T> | null | undefined,
): T;
