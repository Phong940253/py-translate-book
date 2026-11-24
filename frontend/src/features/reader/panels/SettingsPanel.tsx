/** Typography, page theme, and the reading-mode switches. */
import { AlignJustify, AlignLeft, Minus, Plus, RotateCcw, X } from "lucide-react";
import { cn } from "../../../lib/cn";
import type { ReaderSettings } from "../settings";
import type { ThemePreset } from "../settings";
import { ReaderPanel } from "../ReaderPanel";
import * as Dialog from "@radix-ui/react-dialog";
import { t } from "../../../lib/i18n";
import { clamp } from "../../../lib/num";
import { FONT_CHOICES, FONT_GROUPS, fontStack } from "../fonts.mjs";

/** Vietnamese titles for the picker's groups; the ids come from fonts.mjs. */
const GROUP_LABELS: Record<string, string> = {
  serif: "Serif",
  sans: "Sans",
  mono: "Mono",
  system: t("Font máy"),
};

export function SettingsPanel({
  settingsOpen,
  setSettingsOpen,
  settings,
  setSettings,
  defaultSettings,
  pageThemes,
}: {
  settingsOpen: boolean;
  setSettingsOpen: (open: boolean) => void;
  settings: ReaderSettings;
  setSettings: React.Dispatch<React.SetStateAction<ReaderSettings>>;
  defaultSettings: ReaderSettings;
  pageThemes: ThemePreset[];
}) {
  return (
    <>
      {/* Settings */}
      <ReaderPanel
        open={settingsOpen}
        onOpenChange={setSettingsOpen}
        modal={false}
        contentClassName="fixed inset-x-0 bottom-0 top-24 z-[110] flex flex-col border-t border-line bg-surface shadow-dialog outline-none sm:inset-x-auto sm:inset-y-auto sm:right-0 sm:top-14 sm:h-[calc(100dvh-3.5rem)] sm:w-[min(94vw,26rem)] sm:border-l sm:border-t-0"
        overlayClassName="fixed inset-x-0 bottom-0 top-24 z-40 bg-black/55 backdrop-blur-sm sm:top-14"
        motion="right"
        drag
      >
        <div className="flex items-center justify-between border-b border-line px-5 py-4">
          <div><Dialog.Title className="text-base font-semibold text-ink">{t("Cài đặt đọc")}</Dialog.Title><Dialog.Description className="mt-0.5 text-xs text-muted">{t("Chỉ áp dụng cho trình đọc này.")}</Dialog.Description></div>
          <Dialog.Close asChild><button className="focus-ring flex h-10 w-10 items-center justify-center rounded-xl text-muted hover:bg-surface-2 hover:text-ink" aria-label={t("Đóng cài đặt")}><X className="h-5 w-5" /></button></Dialog.Close>
        </div>
        <div className="min-h-0 flex-1 space-y-6 overflow-y-auto p-5">
          <section>
            <div className="flex items-center justify-between"><span className="label">{t("Chế độ đọc")}</span><span className="text-xs text-muted">{settings.mode === "page" ? `${settings.columns} cột` : "Cuộn"}</span></div>
            <div className="mt-3 flex gap-2">
              <button className={cn("btn flex-1", settings.mode === "scroll" ? "btn-primary" : "btn-secondary")} onClick={() => setSettings((prev) => ({ ...prev, mode: "scroll" }))}>Cuộn</button>
              <button className={cn("btn flex-1", settings.mode === "page" ? "btn-primary" : "btn-secondary")} onClick={() => setSettings((prev) => ({ ...prev, mode: "page" }))}>Trang</button>
            </div>
            {settings.mode === "page" ? (
              <div className="mt-2 flex gap-2">
                {[1, 2].map((columns) => <button key={columns} className={cn("btn flex-1 min-h-8 text-xs", settings.columns === columns ? "btn-primary" : "btn-secondary")} onClick={() => setSettings((prev) => ({ ...prev, columns: columns as 1 | 2 }))}>{columns} cột</button>)}
              </div>
            ) : null}
          </section>

          <section>
            <div className="flex items-center justify-between"><label className="label" htmlFor="reader-size">Cỡ chữ</label><span className="text-xs tabular-nums text-muted">{settings.size}px</span></div>
            <input id="reader-size" className="mt-3 h-1.5 w-full accent-[var(--color-accent)]" type="range" min="15" max="32" step="1" value={settings.size} onChange={(event) => setSettings((prev) => ({ ...prev, size: Number(event.target.value) }))} />
          </section>
          <section>
            <div className="flex items-center justify-between"><label className="label" htmlFor="reader-lh">{t("Giãn dòng")}</label><span className="text-xs tabular-nums text-muted">{settings.lh.toFixed(2)}</span></div>
            <input id="reader-lh" className="mt-3 h-1.5 w-full accent-[var(--color-accent)]" type="range" min="1.35" max="2.2" step="0.05" value={settings.lh} onChange={(event) => setSettings((prev) => ({ ...prev, lh: Number(event.target.value) }))} />
          </section>
          <section>
            <div className="flex items-center justify-between"><label className="label" htmlFor="reader-width">{t("Độ rộng cột chữ")}</label><span className="text-xs tabular-nums text-muted">{settings.width}px</span></div>
            <input id="reader-width" className="mt-3 h-1.5 w-full accent-[var(--color-accent)]" type="range" min="520" max="1120" step="20" value={settings.width} onChange={(event) => setSettings((prev) => ({ ...prev, width: Number(event.target.value) }))} />
          </section>
          <section>
            <div className="flex items-center justify-between"><label className="label" htmlFor="reader-ls">{t("Giãn chữ")}</label><span className="text-xs tabular-nums text-muted">{settings.ls}px</span></div>
            <input id="reader-ls" className="mt-3 h-1.5 w-full accent-[var(--color-accent)]" type="range" min="0" max="4" step="0.5" value={settings.ls} onChange={(event) => setSettings((prev) => ({ ...prev, ls: Number(event.target.value) }))} />
          </section>
          <section>
            <div className="flex items-center justify-between"><label className="label" htmlFor="reader-margin">Lề trang</label><span className="text-xs tabular-nums text-muted">{settings.margin}px</span></div>
            <input id="reader-margin" className="mt-3 h-1.5 w-full accent-[var(--color-accent)]" type="range" min="8" max="64" step="4" value={settings.margin} onChange={(event) => setSettings((prev) => ({ ...prev, margin: Number(event.target.value) }))} />
          </section>

          <section>
            <span className="label">{t("Khoảng cách đoạn")}</span>
            <div className="mt-3 grid grid-cols-3 gap-2">
              {[{ value: 0.55, label: "Chặt" }, { value: 0.75, label: "Vừa" }, { value: 1, label: "Rộng" }].map((item) => (
                <button
                  key={item.value}
                  type="button"
                  className={cn("btn min-h-8 text-xs", Math.abs(settings.gap - item.value) < 0.01 ? "btn-primary" : "btn-secondary")}
                  aria-pressed={Math.abs(settings.gap - item.value) < 0.01}
                  onClick={() => setSettings((prev) => ({ ...prev, gap: item.value }))}
                >
                  {t(item.label)}
                </button>
              ))}
            </div>
          </section>
          <section>
            <span className="label">{t("Thụt đầu dòng")}</span>
            <div className="mt-3 grid grid-cols-2 gap-2">
              {[{ value: 0, label: "Không" }, { value: 1.5, label: "1,5 chữ" }].map((item) => (
                <button
                  key={item.value}
                  type="button"
                  className={cn("btn min-h-8 text-xs", settings.indent === item.value ? "btn-primary" : "btn-secondary")}
                  aria-pressed={settings.indent === item.value}
                  onClick={() => setSettings((prev) => ({ ...prev, indent: item.value }))}
                >
                  {t(item.label)}
                </button>
              ))}
            </div>
          </section>

          <section>
            <div className="flex items-center justify-between">
              <span className="label">{t("Kiểu chữ")}</span>
              <span className="text-xs text-muted">{FONT_CHOICES.find((item) => item.id === settings.family)?.label ?? ""}</span>
            </div>
            {/* 33 faces in a list as tall as the panel itself would push every
                other setting off screen, so the picker scrolls in place. The
                groups keep the serif reading faces at the top, where the choice
                that matters for a novel is. */}
            <div className="mt-3 max-h-72 space-y-3 overflow-y-auto rounded-xl border border-line bg-surface-2/50 p-2">
              {FONT_GROUPS.map((group) => (
                <div key={group}>
                  <span className="block px-1 pb-1 text-[10px] font-semibold uppercase tracking-wide text-faint">{GROUP_LABELS[group]}</span>
                  <div className="grid grid-cols-2 gap-2">
                    {FONT_CHOICES.filter((item) => item.group === group).map((item) => (
                      <button
                        key={item.id}
                        type="button"
                        data-font={item.id}
                        className={cn(
                          "focus-ring rounded-xl border px-3 py-2 text-left transition-colors",
                          settings.family === item.id ? "border-accent bg-accent-soft" : "border-line bg-surface hover:border-accent/40",
                        )}
                        onClick={() => setSettings((prev) => ({ ...prev, family: item.id }))}
                        aria-pressed={settings.family === item.id}
                        title={item.bundled ? t("Có sẵn offline") : t("Font của máy")}
                      >
                        <span className="block text-lg leading-tight" style={{ fontFamily: fontStack(item.id) }}>{item.sample}</span>
                        <span className="mt-0.5 block truncate text-[11px] text-muted">{item.label}</span>
                      </button>
                    ))}
                  </div>
                </div>
              ))}
            </div>
            <p className="mt-2 text-[11px] text-faint">{t("Mọi kiểu chữ ở đây đều có đủ dấu tiếng Việt. Font của app đi kèm máy chủ nên đọc offline được; nhóm “Font máy” lấy từ thiết bị đang đọc.")}</p>
            <label className="mt-3 flex items-center gap-2 text-sm text-muted"><input type="checkbox" className="h-4 w-4 accent-[var(--color-accent)]" checked={settings.overrideFont} onChange={(event) => setSettings((prev) => ({ ...prev, overrideFont: event.target.checked }))} /> {t("Luôn dùng font đã chọn")}</label>
          </section>

          <section>
            <span className="label">{t("Căn chữ")}</span>
            <div className="mt-3 flex gap-2">
              <button className={cn("btn flex-1", settings.align === "left" ? "btn-primary" : "btn-secondary")} onClick={() => setSettings((prev) => ({ ...prev, align: "left" }))}><AlignLeft className="h-4 w-4" /> {t("Trái")}</button>
              <button className={cn("btn flex-1", settings.align === "justify" ? "btn-primary" : "btn-secondary")} onClick={() => setSettings((prev) => ({ ...prev, align: "justify" }))}><AlignJustify className="h-4 w-4" /> {t("Đều")}</button>
            </div>
            <label className="mt-3 flex items-center gap-2 text-sm text-muted"><input type="checkbox" className="h-4 w-4 accent-[var(--color-accent)]" checked={settings.breakWords} onChange={(event) => setSettings((prev) => ({ ...prev, breakWords: event.target.checked }))} /> {t("Ngắt từ dài")}</label>
          </section>

          <section>
            <span className="label">{t("Nền trang đọc")}</span>
            <div className="mt-3 grid grid-cols-2 gap-2">
              {pageThemes.map((item) => (
                <button key={item.id} className={cn("flex items-center gap-2 rounded-xl border p-2 text-left text-xs transition-colors duration-150", settings.pageTheme === item.id ? "border-accent bg-accent-soft text-accent" : "border-line bg-surface-2 text-muted hover:border-accent/40")} onClick={() => setSettings((prev) => ({ ...prev, pageTheme: item.id }))}>
                  <span className={cn("h-5 w-5 shrink-0 rounded border border-line-strong", item.swatch)} />{item.label}
                </button>
              ))}
            </div>
            {settings.pageTheme === "custom" ? (
              <div className="mt-3 grid grid-cols-2 gap-2">
                <label className="space-y-1 text-xs text-muted">Nền<input className="input h-9 p-1" type="color" value={settings.customBg} onChange={(event) => setSettings((prev) => ({ ...prev, customBg: event.target.value }))} /></label>
                <label className="space-y-1 text-muted">Chữ<input className="input h-9 p-1" type="color" value={settings.customFg} onChange={(event) => setSettings((prev) => ({ ...prev, customFg: event.target.value }))} /></label>
              </div>
            ) : null}
          </section>

          <section>
            <span className="label">{t("Đêm & ánh sáng")}</span>
            <div className="mt-3 grid grid-cols-3 gap-2">
              {[
                { value: "off", label: t("Tắt") },
                { value: "22-6", label: "22h – 6h" },
                { value: "19-7", label: "19h – 7h" },
              ].map((item) => (
                <button
                  key={item.value}
                  type="button"
                  className={cn("btn min-h-8 text-xs", settings.autoNight === item.value ? "btn-primary" : "btn-secondary")}
                  aria-pressed={settings.autoNight === item.value}
                  onClick={() => setSettings((prev) => ({ ...prev, autoNight: item.value as ReaderSettings["autoNight"] }))}
                >
                  {item.label}
                </button>
              ))}
            </div>
            <p className="mt-1 text-[11px] text-faint">{t("Trong khung giờ này, nền sáng tự chuyển sang nền tối. Nền đã tối hoặc màu tự chọn thì giữ nguyên.")}</p>
            <div className="mt-4 flex items-center justify-between"><label className="label" htmlFor="reader-warm">{t("Đèn nền ấm")}</label><span className="text-xs tabular-nums text-muted">{Math.round((settings.warm || 0) * 100)}%</span></div>
            <input
              id="reader-warm"
              className="mt-3 h-1.5 w-full accent-[var(--color-accent)]"
              type="range"
              min="0"
              max="100"
              step="10"
              value={Math.round((settings.warm || 0) * 100)}
              onChange={(event) => setSettings((prev) => ({ ...prev, warm: Number(event.target.value) / 100 }))}
            />
          </section>

          <div className="flex items-center gap-2">
            <button className="btn btn-secondary flex-1" onClick={() => setSettings((prev) => ({ ...prev, size: clamp(prev.size - 1, 15, 32) }))}><Minus className="h-4 w-4" /> Nhỏ</button>
            <button className="btn btn-secondary flex-1" onClick={() => setSettings((prev) => ({ ...prev, size: clamp(prev.size + 1, 15, 32) }))}><Plus className="h-4 w-4" /> Lớn</button>
          </div>
          <button className="btn btn-ghost w-full text-xs" onClick={() => setSettings(defaultSettings)}><RotateCcw className="h-3.5 w-3.5" /> {t("Khôi phục mặc định")}</button>
        </div>
      </ReaderPanel>
    </>
  );
}
