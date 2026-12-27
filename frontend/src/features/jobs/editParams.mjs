// Which job parameters the edit form may send back.
//
// The editor starts from the job's own params, which also carry values that are
// not editable here. Sending an unknown one makes PATCH answer "unsupported job
// properties" and the whole save fails, so only this list goes out. The form has
// fields for the segment caps and the server takes them; left off this list, an
// edit to them was reported as saved and never sent.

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
  "segment_max_chars",
  "segment_max_segments",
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
