import { useEffect, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Link } from "react-router-dom";
import { FileSearch, Loader2, Search, X } from "lucide-react";
import { searchLibrary } from "../../lib/api";
import { t } from "../../lib/i18n";

/**
 * Full-text search across every book in the library.
 *
 * The box next to it filters *cards* (title, filename, author) and answers
 * instantly. This one has to parse every EPUB, so it is a explicit action that
 * runs in the background and reports how many books it has covered so far.
 */
export function ContentSearch({
  query,
  onClose,
}: {
  query: string;
  onClose: () => void;
}) {
  const [active, setActive] = useState("");
  const haystack = query.trim();

  useEffect(() => {
    setActive("");
  }, [haystack]);

  const search = useQuery({
    queryKey: ["library-search", active],
    queryFn: () => searchLibrary(active),
    enabled: Boolean(active),
    refetchInterval: (result) =>
      result.state.data?.state === "running" ? 1500 : false,
  });

  const data = search.data;
  const running = data?.state === "running";

  return (
    <section className="card space-y-3 p-4" data-testid="content-search">
      <div className="flex flex-wrap items-center justify-between gap-2">
        <h2 className="flex items-center gap-2 text-sm font-semibold text-ink">
          <FileSearch className="h-4 w-4 text-accent" /> {t("Tìm trong nội dung sách")}
        </h2>
        <div className="flex items-center gap-2">
          {active ? (
            <button type="button" className="btn btn-ghost min-h-8 px-2 text-xs" onClick={onClose}>
              <X className="h-3.5 w-3.5" /> {t("Đóng")}
            </button>
          ) : null}
          <button
            type="button"
            className="btn btn-secondary min-h-8 px-3 text-xs"
            disabled={haystack.length < 2 || running || active === haystack}
            onClick={() => setActive(haystack)}
          >
            {running ? <Loader2 className="h-3.5 w-3.5 animate-spin" /> : <Search className="h-3.5 w-3.5" />}
            {t("Tìm trong {n} sách", { n: data?.total || "" })}
          </button>
        </div>
      </div>

      <p className="text-[12px] leading-5 text-muted">
        {!active
          ? t("Ô tìm phía trên chỉ lọc theo tên sách. Bấm nút này để tìm trong toàn bộ nội dung — sẽ đọc lần lượt từng EPUB nên chạy nền và báo tiến độ.")
          : running
            ? t("Đang đọc {done}/{all} sách · {hits} chỗ khớp", { done: data?.scanned ?? 0, all: data?.total ?? 0, hits: data?.hits ?? 0 })
            : t("{hits} chỗ khớp trong {done} sách", { hits: data?.hits ?? 0, done: data?.scanned ?? 0 })}
      </p>

      {data?.error ? <p className="text-xs text-danger">{data.error}</p> : null}

      {data?.results?.length ? (
        <ul className="max-h-80 space-y-1.5 overflow-auto pr-1">
          {(data.results ?? []).map((hit) => (
            <li key={`${hit.book_id}-${hit.chapter}`} className="rounded-lg border border-line bg-surface-2/60 p-2">
              <Link
                className="text-[12px] font-medium text-accent hover:underline"
                to={`/read?path=${encodeURIComponent(hit.path || hit.book_id)}&n=${hit.chapter}`}
                title={t("Mở sách ở chương này")}
              >
                {hit.title || hit.book_id} · {t("chương {n}", { n: hit.chapter })}
              </Link>
              <p className="mt-0.5 line-clamp-2 text-[12px] leading-4 text-muted">{hit.snippet}</p>
            </li>
          ))}
        </ul>
      ) : null}
    </section>
  );
}
