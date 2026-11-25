export type AndroidNative = { setState?: (state: string) => void; insets?: () => string };

export function installAndroidBridge(target?: unknown): () => void;
export function pushAndroidState(native: AndroidNative | null | undefined): string;
export function applyInsets(target?: unknown, native?: AndroidNative | null): string;
