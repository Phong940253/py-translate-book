import { useState } from "react";
import { Check, RotateCcw, Server } from "lucide-react";

import { apiBase, defaultBase, saveApiBase } from "../../lib/apiBase.mjs";
import { t } from "../../lib/i18n";

/**
 * Which Flask server the app talks to.
 *
 * Empty means "the server that served this page", which is how the browser
 * build has always worked. The Android build is served from
 * `https://localhost` (bundled assets, so it opens offline), so it needs the
 * address of the computer running the app: without one every request would go
 * to the phone itself.
 */
export function ServerCard() {
  const [value, setValue] = useState(() => apiBase());
  const [saved, setSaved] = useState(false);

  const commit = (next: string) => {
    saveApiBase(next);
    setValue(apiBase());
    setSaved(true);
    // The service worker has to learn the new address, and every cached query
    // belongs to the old server: a reload is the honest way to switch.
    window.setTimeout(() => window.location.reload(), 400);
  };

  return (
    <section className="card p-5 sm:p-6">
      <div className="flex items-center gap-3">
        <span className="flex h-10 w-10 items-center justify-center rounded-xl bg-surface-2 text-accent">
          <Server className="h-5 w-5" />
        </span>
        <div>
          <h2 className="text-base font-semibold text-ink">{t("Máy chủ")}</h2>
          <p className="text-sm text-muted">
            {t("Địa chỉ máy tính chạy bản dịch. Trong app Android, mặc định là máy chủ ở nhà — đổi ở đây nếu router cấp IP khác.")}
          </p>
        </div>
      </div>
      <div className="mt-4 flex flex-col gap-2 sm:flex-row">
        <input
          className="focus-ring w-full rounded-xl border border-line bg-surface-2 px-3 py-2 font-mono text-sm text-ink"
          placeholder="192.168.1.10:5000"
          value={value}
          spellCheck={false}
          onChange={(event) => setValue(event.target.value)}
          onKeyDown={(event) => {
            if (event.key === "Enter") commit(value);
          }}
        />
        <button className="focus-ring rounded-xl bg-accent px-4 py-2 text-sm font-medium text-white" onClick={() => commit(value)}>
          {saved ? <Check className="h-4 w-4" /> : t("Lưu")}
        </button>
        <button
          className="focus-ring flex items-center justify-center gap-2 rounded-xl border border-line px-4 py-2 text-sm text-muted hover:text-ink"
          onClick={() => commit("")}
          title={defaultBase() || t("Dùng máy chủ đang mở trang")}
        >
          <RotateCcw className="h-4 w-4" />
          {t("Mặc định")}
        </button>
      </div>
      <p className="mt-3 text-xs text-muted">
        {apiBase()
          ? t("Yêu cầu đang gửi tới") + ": " + apiBase()
          : t("Đang dùng máy chủ đang mở trang này.")}
      </p>
    </section>
  );
}
