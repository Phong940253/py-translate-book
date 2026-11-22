/**
 * API client — config.
 *
 * Part of the frontend API client; `lib/api` re-exports every module so callers
 * keep importing from `../lib/api`.
 */

import type { Illustration } from "./reader";
import { request } from "./http";

export type ProviderInfo = {
  name: string;
  type: string;
  has_key: boolean;
  needs_key: boolean;
  ready: boolean;
  base_url: string;
  model: string;
  show_base: boolean;
  models_text: string;
  has_models: boolean;
  removable: boolean;
};

export type KeysPayload = {
  providers: ProviderInfo[];
  model_suggestions: Record<string, string[]>;
  engine_missing: string[];
  config_path: string;
};

export type ConfigField = {
  path: string;
  kind: "int" | "float" | "bool" | "str" | "text";
  value: unknown;
  extra: { min?: number; max?: number; step?: number; rows?: number };
  label: string;
  label_text: string;
};

export type ConfigGroup = {
  label: string;
  label_text: string;
  fields: ConfigField[];
};

export type SettingsPayload = {
  groups: ConfigGroup[];
  locale: string;
};

export function getKeys() {
  return request<KeysPayload>("/api/config/keys");
}

export function saveKeys(providers: Array<Partial<ProviderInfo> & { name: string }>) {
  return request<KeysPayload>("/api/config/keys", {
    method: "PUT",
    body: JSON.stringify({ providers }),
  });
}

export function addProvider(values: { name: string; base_url: string; api_key?: string; model?: string }) {
  return request<KeysPayload>("/api/config/keys/providers", {
    method: "POST",
    body: JSON.stringify(values),
  });
}

export function removeProvider(id: string) {
  return request<KeysPayload>(`/api/config/keys/providers/${encodeURIComponent(id)}`, {
    method: "DELETE",
  });
}

export function fetchModels(engine: string) {
  return request<{ models: string[]; source?: string; error?: string }>(
    `/api/config/models?engine=${encodeURIComponent(engine)}`,
  );
}

export function getSettingsConfig() {
  return request<SettingsPayload>("/api/config/settings");
}

export function saveSettingsConfig(values: Record<string, unknown>) {
  return request<SettingsPayload & { ok: boolean }>("/api/config/settings", {
    method: "PUT",
    body: JSON.stringify({ values }),
  });
}

export function getAdvancedConfig() {
  return request<{ text: string; config_path: string }>("/api/config");
}

export function saveAdvancedConfig(text: string) {
  return request<{ ok: boolean; text: string }>("/api/config", {
    method: "PUT",
    body: JSON.stringify({ text }),
  });
}

export function testDiscord() {
  return request<{ success: boolean }>("/api/config/test-discord", { method: "POST" });
}

export function getIllustrations() {
  return request<{ images: Illustration[]; dir: string }>("/api/illustrations");
}
