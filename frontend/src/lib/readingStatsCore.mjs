// Pure reading-statistics logic (no storage, no DOM) so node tests can import
// it directly, following the mediaController/backgroundAudio pattern.
//
// The reader feeds this module through lib/readingStats.ts, which owns the
// localStorage side.  Everything here is a pure function of the stats object.

export const VERSION = 2;

/** Seconds credited per recordReading() call, so a tab left open cannot add
 *  an hour of "reading" in one tick. */
export const MAX_SECONDS_PER_TICK = 60;

export function emptyStats() {
  return { version: VERSION, days: {}, books: {}, chapters: {} };
}

export function dayKey(timestamp) {
  const date = new Date(timestamp);
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

/** Accept v1 payloads (days + books only) and fill in the chapter map. */
export function normalizeStats(raw) {
  if (!raw || typeof raw !== "object") return emptyStats();
  const days = raw.days && typeof raw.days === "object" ? raw.days : {};
  const books = raw.books && typeof raw.books === "object" ? raw.books : {};
  const chapters = raw.chapters && typeof raw.chapters === "object" ? raw.chapters : {};
  const version = Number(raw.version || 0);
  if (version !== VERSION && version !== 1) return emptyStats();
  return { version: VERSION, days, books, chapters };
}

function emptyDay() {
  return { seconds: 0, sessions: 0, chapters: 0, books: [] };
}

function ensureDay(stats, key) {
  if (!stats.days[key]) stats.days[key] = emptyDay();
  return stats.days[key];
}

function ensureBook(stats, book, now) {
  let current = stats.books[book.path];
  if (!current) {
    current = {
      path: book.path,
      title: book.title,
      author: book.author ?? null,
      seconds: 0,
      sessions: 0,
      chapters: 0,
      lastChapter: 0,
      totalChapters: book.totalChapters || 0,
      firstReadAt: now,
      lastReadAt: now,
    };
    stats.books[book.path] = current;
  }
  if (book.title) current.title = book.title;
  if (book.author !== undefined && book.author !== null) current.author = book.author;
  if (book.totalChapters) current.totalChapters = book.totalChapters;
  current.lastReadAt = now;
  return current;
}

function ensureChapter(stats, path, chapter, now) {
  if (!stats.chapters[path]) stats.chapters[path] = {};
  const key = String(chapter);
  if (!stats.chapters[path][key]) {
    stats.chapters[path][key] = { seconds: 0, visits: 0, lastReadAt: now };
  }
  return stats.chapters[path][key];
}

export function applySession(stats, book, now) {
  const day = ensureDay(stats, dayKey(now));
  day.sessions += 1;
  if (!day.books.includes(book.path)) day.books.push(book.path);
  const current = ensureBook(stats, book, now);
  current.sessions += 1;
  return stats;
}

export function applyReading(stats, input, now) {
  const seconds = Number(input.seconds);
  if (!Number.isFinite(seconds) || seconds <= 0) return stats;
  const credited = Math.min(seconds, MAX_SECONDS_PER_TICK);

  const day = ensureDay(stats, dayKey(now));
  day.seconds += credited;
  if (!day.books.includes(input.path)) day.books.push(input.path);

  const current = ensureBook(stats, input, now);
  current.seconds += credited;
  if (input.chapter) current.lastChapter = Math.max(current.lastChapter, input.chapter);

  if (input.chapter) {
    const chapter = ensureChapter(stats, input.path, input.chapter, now);
    chapter.seconds += credited;
    chapter.lastReadAt = now;
  }
  return stats;
}

export function applyChapterRead(stats, path, now) {
  const book = stats.books[path];
  if (book) book.chapters += 1;
  const day = ensureDay(stats, dayKey(now));
  day.chapters += 1;
  return stats;
}

export function markChapterVisit(stats, path, chapter, now) {
  if (!path || !chapter) return stats;
  const row = ensureChapter(stats, path, chapter, now);
  row.visits += 1;
  row.lastReadAt = now;
  return stats;
}

/** One entry per day of the window, oldest first, zero-filled. */
export function dayWindow(stats, period, now = Date.now()) {
  const out = [];
  for (let index = period - 1; index >= 0; index -= 1) {
    const date = new Date(now);
    date.setHours(12, 0, 0, 0);
    date.setDate(date.getDate() - index);
    const key = dayKey(date.getTime());
    out.push({ key, value: stats.days[key] ?? emptyDay() });
  }
  return out;
}

export function totals(days) {
  return days.reduce(
    (sum, day) => ({
      seconds: sum.seconds + (day.value.seconds || 0),
      sessions: sum.sessions + (day.value.sessions || 0),
      chapters: sum.chapters + (day.value.chapters || 0),
    }),
    { seconds: 0, sessions: 0, chapters: 0 },
  );
}

export function bestDay(days) {
  return days.reduce(
    (best, day) => ((day.value.seconds || 0) > (best?.value.seconds || 0) ? day : best),
    null,
  );
}

/** Consecutive days with reading time, ending today (or yesterday). */
export function streakDays(stats, now = Date.now()) {
  let count = 0;
  for (let index = 0; index < 3650; index += 1) {
    const date = new Date(now);
    date.setHours(12, 0, 0, 0);
    date.setDate(date.getDate() - index);
    const day = stats.days[dayKey(date.getTime())];
    if (!day?.seconds) {
      // Today may not have been read yet: the streak may still be alive.
      if (index === 0) continue;
      break;
    }
    count += 1;
  }
  return count;
}

export function bookSummaries(stats) {
  const list = Object.values(stats.books).sort((a, b) => b.lastReadAt - a.lastReadAt);
  const total = list.reduce((sum, book) => sum + book.seconds, 0);
  return list.map((book) => ({
    ...book,
    chaptersTracked: Object.keys(stats.chapters[book.path] || {}).length,
    percent: total ? Math.round((book.seconds / total) * 100) : 0,
    secondsPerChapter: book.chapters ? Math.round(book.seconds / book.chapters) : 0,
  }));
}

/** Per-chapter rows for one book, sorted by chapter number. */
export function chapterRows(stats, path) {
  const rows = Object.entries(stats.chapters[path] || {})
    .map(([chapter, value]) => ({
      chapter: Number(chapter),
      seconds: value.seconds || 0,
      visits: value.visits || 0,
      lastReadAt: value.lastReadAt || 0,
    }))
    .filter((row) => Number.isFinite(row.chapter))
    .sort((a, b) => a.chapter - b.chapter);
  const total = rows.reduce((sum, row) => sum + row.seconds, 0);
  const max = rows.reduce((value, row) => Math.max(value, row.seconds), 0);
  return rows.map((row) => ({
    ...row,
    percent: total ? Math.round((row.seconds / total) * 100) : 0,
    share: max ? row.seconds / max : 0,
  }));
}

/** Rough read-aloud speed used to convert words into reading time. */
export function formatDuration(seconds) {
  const minutes = Math.round(Math.max(0, seconds || 0) / 60);
  if (minutes < 60) return `${minutes} phút`;
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  return rest ? `${hours}g ${rest}p` : `${hours} giờ`;
}

export function formatClock(seconds) {
  const total = Math.max(0, Math.round(seconds || 0));
  const hours = Math.floor(total / 3600);
  const minutes = Math.floor((total % 3600) / 60);
  const rest = total % 60;
  if (hours) return `${hours}:${String(minutes).padStart(2, "0")}:${String(rest).padStart(2, "0")}`;
  return `${minutes}:${String(rest).padStart(2, "0")}`;
}

const NICE_STEPS = [30, 60, 120, 300, 600, 900, 1800, 3600, 7200, 10800, 21600, 43200];

/** Y-axis scale for the daily bar chart: a rounded maximum plus labelled ticks
 *  (0 in the middle and at the top) so the bar heights mean something without
 *  hovering. */
export function chartScale(maxSeconds, ticks = 3) {
  const peak = Math.max(1, Number(maxSeconds) || 0);
  // Pick a round step for the gaps between grid lines (not for the top), so
  // every label is a round duration: 0 / 10 / 20 / 30 phút, never 7 or 13.
  const step = NICE_STEPS.find((value) => value >= peak / ticks) || NICE_STEPS[NICE_STEPS.length - 1];
  const top = step * ticks;
  const values = [];
  for (let index = ticks; index >= 0; index -= 1) values.push(step * index);
  return { top, step, ticks: values.map((value) => ({ value, label: formatDuration(value) })) };
}

/** Indices of the x labels to draw: at most `maxLabels`, always the last day. */
export function labelIndices(count, maxLabels) {
  if (count <= 0) return [];
  if (count <= maxLabels) return Array.from({ length: count }, (_, index) => index);
  const step = Math.ceil(count / maxLabels);
  const out = [];
  for (let index = count - 1; index >= 0; index -= step) out.unshift(index);
  return out;
}

/**
 * Fold totals reported by other devices into the local stats.
 *
 * The server keeps one aggregate per device (idempotent to re-post), so the
 * number it returns already includes this browser. Taking the *maximum* per day
 * and per book therefore shows everything both devices did without ever
 * counting the same minute twice; chapters stay per-device because a chapter map
 * cannot be merged without double counting visits.
 */
export function mergeReadingStats(stats, remote) {
  if (!remote || typeof remote !== "object") return stats;
  const days = { ...stats.days };
  for (const [key, value] of Object.entries(remote.days || {})) {
    const seconds = Number(value) || 0;
    if (seconds <= 0) continue;
    const current = days[key];
    if (!current) days[key] = { ...emptyDay(), seconds };
    else if (seconds > (current.seconds || 0)) days[key] = { ...current, seconds };
  }
  const books = { ...stats.books };
  for (const [path, info] of Object.entries(remote.books || {})) {
    const seconds = Number(info?.seconds) || 0;
    if (!path || seconds <= 0) continue;
    const current = books[path];
    if (!current) {
      books[path] = {
        path,
        title: info.title || path,
        author: info.author ?? null,
        seconds,
        sessions: 0,
        chapters: Number(info.chapters) || 0,
        lastChapter: 0,
        totalChapters: 0,
        firstReadAt: Number(info.lastReadAt) || 0,
        lastReadAt: Number(info.lastReadAt) || 0,
      };
    } else if (seconds > (current.seconds || 0)) {
      books[path] = { ...current, seconds };
    }
  }
  return { ...stats, days, books };
}

// --- Outlier repair -------------------------------------------------------
//
// The idle bug credited every interval while a tab was visible, so single
// chapters ended up with time nobody spent reading them. Chapters are the only
// place that detail still exists (the server keeps aggregates), so the repair is
// winsorisation at load time:
//
//   * a chapter is judged against its own book, never across books — a 50-chapter
//     book and a 900-chapter one have different chapter lengths;
//   * the fence is `max(2 × median, Q3 + 3 × IQR)`: the IQR rule catches a real
//     tail, the median rule keeps a genuinely long chapter (a book whose chapters
//     are uniform has a tiny IQR, and trimming it to Q3 would punish reading);
//   * a book with fewer than SANITIZE_MIN_SAMPLE timed chapters has no
//     distribution to judge against, so it is left alone;
//   * a trimmed chapter keeps its time at the fence rather than being deleted:
//     the chapter was read, only the clock was wrong.

export const SANITIZE_MIN_SAMPLE = 5;

export function quantile(sorted, q) {
  if (!sorted.length) return 0;
  const pos = (sorted.length - 1) * q;
  const low = Math.floor(pos);
  const high = Math.ceil(pos);
  if (low === high) return sorted[low];
  return sorted[low] + (sorted[high] - sorted[low]) * (pos - low);
}

/** Upper bound for one chapter's seconds in a book, 0 when there is no sample. */
export function chapterFence(values) {
  const sorted = values.filter((v) => Number.isFinite(v) && v > 0).sort((a, b) => a - b);
  if (sorted.length < SANITIZE_MIN_SAMPLE) return 0;
  const iqrFence = quantile(sorted, 0.75) + 3 * (quantile(sorted, 0.75) - quantile(sorted, 0.25));
  const medianFence = 2 * quantile(sorted, 0.5);
  return Math.round(Math.max(iqrFence, medianFence));
}

/**
 * Trim chapters that can only exist because time was credited while nobody was
 * reading, and drop the same seconds from the book and day totals.
 * @returns {{ stats: object, removed: Array<{path: string, chapter: string, from: number, to: number}> }}
 */
export function sanitizeStats(stats) {
  const removed = [];
  for (const [path, chapters] of Object.entries(stats.chapters || {})) {
    const entries = Object.entries(chapters || {});
    const fence = chapterFence(entries.map(([, value]) => Number(value?.seconds)));
    if (!fence) continue;
    let excess = 0;
    for (const [chapter, value] of entries) {
      const seconds = Number(value?.seconds);
      if (!Number.isFinite(seconds) || seconds <= fence) continue;
      excess += seconds - fence;
      value.seconds = fence;
      removed.push({ path, chapter, from: seconds, to: fence });
    }
    const book = stats.books?.[path];
    if (book && excess > 0) {
      book.seconds = Math.max(0, Math.round((Number(book.seconds) || 0) - excess));
    }
  }
  // A day cannot hold more time than every book has taken in total. The same bug
  // inflated the daily keys, and the book total is the only bound that needs no
  // invention: if the days add up to more, they are scaled down together.
  const bookTotal = Object.values(stats.books || {}).reduce(
    (sum, book) => sum + (Number(book?.seconds) || 0),
    0,
  );
  const days = Object.values(stats.days || {});
  const dayTotal = days.reduce((sum, day) => sum + (Number(day?.seconds) || 0), 0);
  if (bookTotal > 0 && dayTotal > bookTotal) {
    const scale = bookTotal / dayTotal;
    for (const day of days) day.seconds = Math.round((Number(day.seconds) || 0) * scale);
  }
  return { stats, removed };
}
