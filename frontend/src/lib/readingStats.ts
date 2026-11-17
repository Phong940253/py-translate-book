const STORAGE_KEY = "v2.readingStats";
const VERSION = 1;

export type ReadingDay = {
  seconds: number;
  sessions: number;
  chapters: number;
  books: string[];
};

export type ReadingBook = {
  path: string;
  title: string;
  author: string | null;
  seconds: number;
  sessions: number;
  chapters: number;
  lastChapter: number;
  totalChapters: number;
  firstReadAt: number;
  lastReadAt: number;
};

export type ReadingStats = {
  version: number;
  days: Record<string, ReadingDay>;
  books: Record<string, ReadingBook>;
};

function emptyStats(): ReadingStats {
  return { version: VERSION, days: {}, books: {} };
}

function todayKey(timestamp = Date.now()) {
  const date = new Date(timestamp);
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, "0");
  const day = String(date.getDate()).padStart(2, "0");
  return `${year}-${month}-${day}`;
}

function load(): ReadingStats {
  try {
    const raw = JSON.parse(localStorage.getItem(STORAGE_KEY) || "") as Partial<ReadingStats>;
    if (!raw || typeof raw !== "object" || raw.version !== VERSION) return emptyStats();
    return {
      version: VERSION,
      days: raw.days && typeof raw.days === "object" ? raw.days : {},
      books: raw.books && typeof raw.books === "object" ? raw.books : {},
    };
  } catch {
    return emptyStats();
  }
}

function save(stats: ReadingStats) {
  try {
    localStorage.setItem(STORAGE_KEY, JSON.stringify(stats));
  } catch {
    // Statistics are best-effort when storage is disabled or full.
  }
}

function mutate(mutator: (stats: ReadingStats) => void) {
  const stats = load();
  mutator(stats);
  save(stats);
}

export function startReadingSession(book: Pick<ReadingBook, "path" | "title" | "author" | "totalChapters">) {
  const now = Date.now();
  const day = todayKey(now);
  mutate((stats) => {
    const currentDay = stats.days[day] ?? { seconds: 0, sessions: 0, chapters: 0, books: [] };
    currentDay.sessions += 1;
    if (!currentDay.books.includes(book.path)) currentDay.books.push(book.path);
    stats.days[day] = currentDay;

    const current = stats.books[book.path];
    stats.books[book.path] = current ?? {
      path: book.path,
      title: book.title,
      author: book.author,
      seconds: 0,
      sessions: 0,
      chapters: 0,
      lastChapter: 0,
      totalChapters: book.totalChapters,
      firstReadAt: now,
      lastReadAt: now,
    };
    stats.books[book.path].sessions += 1;
    stats.books[book.path].title = book.title || stats.books[book.path].title;
    stats.books[book.path].author = book.author ?? stats.books[book.path].author;
    stats.books[book.path].totalChapters = book.totalChapters || stats.books[book.path].totalChapters;
    stats.books[book.path].lastReadAt = now;
  });
}

export function recordReading(input: {
  path: string;
  title: string;
  author: string | null;
  seconds: number;
  chapter: number;
  totalChapters: number;
}) {
  if (!Number.isFinite(input.seconds) || input.seconds <= 0) return;
  const now = Date.now();
  const day = todayKey(now);
  mutate((stats) => {
    const currentDay = stats.days[day] ?? { seconds: 0, sessions: 0, chapters: 0, books: [] };
    currentDay.seconds += Math.min(input.seconds, 60);
    if (!currentDay.books.includes(input.path)) currentDay.books.push(input.path);
    stats.days[day] = currentDay;

    const current = stats.books[input.path] ?? {
      path: input.path,
      title: input.title,
      author: input.author,
      seconds: 0,
      sessions: 0,
      chapters: 0,
      lastChapter: 0,
      totalChapters: input.totalChapters,
      firstReadAt: now,
      lastReadAt: now,
    };
    current.seconds += Math.min(input.seconds, 60);
    current.title = input.title || current.title;
    current.author = input.author ?? current.author;
    current.lastChapter = Math.max(current.lastChapter, input.chapter);
    current.totalChapters = input.totalChapters || current.totalChapters;
    current.lastReadAt = now;
    stats.books[input.path] = current;
  });
}

export function markChapterRead(path: string) {
  mutate((stats) => {
    const book = stats.books[path];
    if (!book) return;
    const day = todayKey();
    const currentDay = stats.days[day] ?? { seconds: 0, sessions: 0, chapters: 0, books: [] };
    currentDay.chapters += 1;
    stats.days[day] = currentDay;
    book.chapters += 1;
  });
}

export function getReadingStats(): ReadingStats {
  return load();
}

export function clearReadingStats() {
  try {
    localStorage.removeItem(STORAGE_KEY);
  } catch {
    // ignore private mode
  }
}

export function formatReadingDuration(seconds: number) {
  const minutes = Math.round(Math.max(0, seconds) / 60);
  if (minutes < 60) return `${minutes} phút`;
  const hours = Math.floor(minutes / 60);
  const rest = minutes % 60;
  return rest ? `${hours}g ${rest}p` : `${hours} giờ`;
}

export function readingDayKey(timestamp: number) {
  return todayKey(timestamp);
}
