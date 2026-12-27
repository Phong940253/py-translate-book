/** The "Rules" tab of a job: who calls whom what, as the translator learned it. */
import { useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { Loader2 } from "lucide-react";
import { getJobRules, type Job } from "../../lib/api";
import { t } from "../../lib/i18n";

type RuleCharacter = {
  names?: string[];
  calls?: Record<string, string>;
  pronouns?: Record<string, string>;
  /** quan hệ (bố con, vợ chồng, bạn thân, người yêu, …) — lives in the entry */
  relations?: Record<string, RuleRelation | string>;
  notes?: string;
};

type RuleRelation = { type?: string; label?: string };

type RulePayload = {
  characters?: Record<string, RuleCharacter>;
  narration_defaults?: Record<string, string>;
  fallback?: string;
  analyses?: Record<string, string>;
  meta?: { chapter?: number | null; total_characters?: number; returned_characters?: number; has_analysis?: boolean };
};

function relationText(info: RuleRelation | string | undefined): string {
  if (!info) return "";
  if (typeof info === "string") return info;
  const type = (info.type || "").trim();
  const label = (info.label || "").trim();
  if (!label) return type;
  if (!type || label === type || label.startsWith(type)) return label;
  return `${type}: ${label}`;
}

export function RulesView({ job }: { job: Job }) {
  const [chapter, setChapter] = useState("");
  const [scope, setScope] = useState<number | null>(null);
  const rules = useQuery({
    queryKey: ["job-rules", job.id, scope],
    queryFn: () => getJobRules(job.id, scope),
    staleTime: 30_000,
  });
  const data = (rules.data || {}) as RulePayload;
  const characters = data.characters || {};
  const analyses = data.analyses || {};
  // quan hệ nằm ngay trong từng nhân vật — gom lại thành danh sách cặp để hiển thị
  const relationEntries = Object.entries(characters).flatMap(([owner, entry]) =>
    Object.entries(entry.relations || {}).map(([target, info]) => [owner, target, info] as const),
  );

  return (
    <div className="space-y-4">
      <div className="flex flex-wrap items-end gap-2">
        <label className="min-w-32 flex-1 space-y-1 sm:max-w-44">
          <span className="label">{t("Lọc theo chương")}</span>
          <input className="input min-h-9 py-1.5 text-xs" type="number" min={1} value={chapter} onChange={(event) => setChapter(event.target.value)} placeholder={t("Tất cả")} />
        </label>
        <button className="btn btn-secondary min-h-9 px-3 text-xs" onClick={() => setScope(chapter ? Number(chapter) : null)}>
          Áp dụng
        </button>
        <button className="btn btn-ghost min-h-9 px-3 text-xs" onClick={() => { setChapter(""); setScope(null); }}>
          {t("Tất cả")}
        </button>
        {rules.isFetching ? <Loader2 className="mb-2 h-4 w-4 animate-spin text-accent" /> : null}
        <span className="mb-2 text-xs text-faint">
          {data.meta?.returned_characters ?? 0}/{data.meta?.total_characters ?? 0} nhân vật
          {scope ? ` · chương ${scope}` : ""}
        </span>
      </div>
      {rules.isError ? <p className="text-sm text-danger">{rules.error instanceof Error ? rules.error.message : "Không tải được rules."}</p> : null}
      {!rules.isLoading && !Object.keys(characters).length ? (
        <p className="rounded-xl border border-dashed border-line p-6 text-center text-sm text-muted">
          Chưa có rules. Rules được tạo dần khi các chương hoàn tất.
        </p>
      ) : null}
      {Object.keys(characters).length ? (
        <div className="grid gap-3 sm:grid-cols-2">
          {Object.entries(characters).map(([name, entry]) => (
            <article key={name} className="rounded-xl border border-line bg-surface-2/50 p-3">
              <h3 className="text-sm font-semibold text-ink">{name}</h3>
              {entry.names?.length ? <p className="mt-1 text-xs text-faint">Tên khác: {entry.names.join(", ")}</p> : null}
              {entry.calls && Object.keys(entry.calls).length ? (
                <ul className="mt-2 space-y-1 text-xs text-muted">
                  {Object.entries(entry.calls).map(([target, call]) => (
                    <li key={target}><span className="text-ink">{target}</span>: {call}</li>
                  ))}
                </ul>
              ) : null}
              {entry.notes ? <p className="mt-2 border-t border-line pt-2 text-xs leading-5 text-muted">{entry.notes}</p> : null}
            </article>
          ))}
        </div>
      ) : null}
      {relationEntries.length ? (
        <section>
          <h3 className="mb-2 text-sm font-semibold text-ink">Quan hệ ({relationEntries.length})</h3>
          <div className="space-y-1 rounded-xl border border-line p-3 text-xs text-muted">
            {relationEntries.map(([owner, target, info]) => (
              <p key={`${owner}→${target}`}>
                <span className="text-ink">{owner}</span> → <span className="text-ink">{target}</span>: {relationText(info)}
              </p>
            ))}
          </div>
        </section>
      ) : null}
      {data.narration_defaults && Object.keys(data.narration_defaults).length ? (
        <section>
          <h3 className="mb-2 text-sm font-semibold text-ink">Narration defaults</h3>
          <div className="space-y-1 rounded-xl border border-line p-3 text-xs text-muted">
            {Object.entries(data.narration_defaults).map(([key, value]) => <p key={key}><span className="text-ink">{key}</span> → {value}</p>)}
          </div>
        </section>
      ) : null}
      {data.fallback ? (
        <section>
          <h3 className="mb-2 text-sm font-semibold text-ink">Fallback</h3>
          <pre className="whitespace-pre-wrap rounded-xl border border-line p-3 text-xs text-muted">{data.fallback}</pre>
        </section>
      ) : null}
      {Object.keys(analyses).length ? (
        <section className="space-y-2">
          <h3 className="text-sm font-semibold text-ink">Phân tích chương ({Object.keys(analyses).length})</h3>
          {Object.entries(analyses).sort(([a], [b]) => Number(a) - Number(b)).map(([n, text]) => (
            <details key={n} className="rounded-xl border border-line bg-surface-2/40">
              <summary className="cursor-pointer px-3 py-2 text-sm text-ink">Chương {n}</summary>
              <pre className="max-h-72 overflow-auto whitespace-pre-wrap border-t border-line p-3 text-xs leading-5 text-muted">{text}</pre>
            </details>
          ))}
        </section>
      ) : null}
    </div>
  );
}
