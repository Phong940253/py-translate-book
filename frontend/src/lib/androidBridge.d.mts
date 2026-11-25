export type AndroidNative = {
  setState?: (state: string) => void;
  insets?: () => string;
  setFullscreen?: (on: string) => void;
};

export function installAndroidBridge(target?: unknown): () => void;
export function pushAndroidState(native: AndroidNative | null | undefined): string;
export function applyInsets(target?: unknown, native?: AndroidNative | null): string;
export function applyFullscreen(
  target: { requestFullscreen?: () => unknown; ownerDocument?: Document | null } | null,
  on: boolean,
  native?: AndroidNative | null,
): { native: boolean };
