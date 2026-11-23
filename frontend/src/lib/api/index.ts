/**
 * Frontend API client.
 *
 * One module per domain; this barrel keeps the old import path
 * (`../lib/api`) working, so call sites never name a file.
 */
export * from "./http";
export * from "./music";
export * from "./library";
export * from "./jobs";
export * from "./reader";
export * from "./tts";
export * from "./auth";
export * from "./config";
