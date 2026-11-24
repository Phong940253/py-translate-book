export declare const FONT_STACKS: Record<string, string>;
export declare const DEFAULT_FAMILY: string;
export declare const FONT_GROUPS: ReadonlyArray<string>;
export declare const FONT_CHOICES: ReadonlyArray<{
  id: string;
  label: string;
  group: string;
  sample: string;
  bundled: boolean;
}>;
export declare function normalizeFamily(value: unknown): string;
export declare function fontStack(value: unknown): string;
