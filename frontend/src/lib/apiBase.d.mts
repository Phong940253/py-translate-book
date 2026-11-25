export declare const BASE_KEY: string;
export declare function normalizeBase(value: string | null | undefined): string;
export declare function setApiBase(value: string | null | undefined): string;
export declare function apiBase(): string;
export declare function saveApiBase(value: string | null | undefined): string;
export declare function apiUrl(path: string): string;
export declare function isNative(): boolean;
export declare function needsServer(): boolean;
