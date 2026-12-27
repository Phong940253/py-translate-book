// The new-job form remembers the last job, and that is only right for the things
// a reader keeps between books (engine, model, languages, voice). What belongs to
// *one* book must not follow into the next: a remembered output file made the new
// translation overwrite the previous book's, and a remembered chapter range or
// "reset checkpoint" was applied to a book it was never meant for.

/** Fields that describe one book, with the value they fall back to. */
export const PER_BOOK = {
  fromChapter: "",
  toChapter: "",
  description: "",
  resetCheckpoint: false,
  disableResume: false,
  precacheFrom: "",
  precacheTo: "",
};

/** Where a translation goes when nobody chose a file. */
export function derivedOutput(input) {
  const path = String(input || "").trim();
  return path ? `${path}.translated.epub` : "";
}

/** The form as the page opens. `query` is what a link asked for. */
export function seedForm(initial, remembered, query = {}) {
  const seed = { ...initial, ...(remembered || {}) };
  if (query.input) {
    Object.assign(seed, PER_BOOK, {
      input: query.input,
      output: query.output || derivedOutput(query.input),
    });
  } else if (query.output) {
    seed.output = query.output;
  }
  if (query.from) seed.fromChapter = query.from;
  return seed;
}

/** Point the form at another book.
 *
 *  The output always follows the book. A per-book field goes back to its default
 *  only while it still holds the remembered value: what was typed on this visit
 *  is meant for the book being chosen. */
export function changeBook(form, input, remembered) {
  if (String(input).trim() === String(form.input).trim()) return { ...form, input };
  const next = { ...form, input, output: derivedOutput(input) };
  for (const [key, blank] of Object.entries(PER_BOOK)) {
    if (remembered && key in remembered && form[key] === remembered[key]) next[key] = blank;
  }
  return next;
}
