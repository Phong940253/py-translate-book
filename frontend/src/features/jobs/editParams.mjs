// Which job parameters the edit form may send back.
//
// The editor starts from the job's own params, which also carry values that are
// not editable here (segment limits, TTS voice, …). Sending them unchanged used
// to be rejected by PATCH as "unsupported job properties", so saving an edit
// failed on a job that had been created with those options.

export const EDITABLE_KEYS = [
  "engine",
  "model",
  "input",
  "output",
  "from_chapter",
  "to_chapter",
  "from_lang",
  "to_lang",
  "description",
  "openai_batch",
  "reset_checkpoint",
  "disable_resume",
  "tts_disk_cache",
  "tts_voice",
  "tts_precache_from",
  "tts_precache_to",
  "global_rules_path",
  "config_path",
];

/**
 * Keep only the keys PATCH accepts, with values the server can coerce.
 * Unknown keys are dropped instead of failing the whole save.
 */
export function pickEditableParams(params) {
  const out = {};
  for (const key of EDITABLE_KEYS) {
    if (!params || !(key in params)) continue;
    const value = params[key];
    if (value === undefined) continue;
    out[key] = value;
  }
  return out;
}
