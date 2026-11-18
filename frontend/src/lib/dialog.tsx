import { useId, useState } from "react";
import { createRoot } from "react-dom/client";
import * as Dialog from "@radix-ui/react-dialog";
import { t } from "./i18n";
import { cn } from "./cn";

type ConfirmOptions = {
  title: string;
  description?: string;
  confirmLabel?: string;
  cancelLabel?: string;
  danger?: boolean;
};

type PromptOptions = {
  title: string;
  label?: string;
  defaultValue?: string;
  placeholder?: string;
  confirmLabel?: string;
  multiline?: boolean;
};

function shell(render: (done: (value: unknown) => void) => React.ReactNode) {
  return new Promise<unknown>((resolve) => {
    const host = document.createElement("div");
    document.body.appendChild(host);
    const root = createRoot(host);
    let closed = false;
    const done = (value: unknown) => {
      if (closed) return;
      closed = true;
      resolve(value);
      // Let Radix finish its close animation before the container disappears.
      window.setTimeout(() => {
        root.unmount();
        host.remove();
      }, 120);
    };
    root.render(render(done));
  });
}

function ConfirmBody({ options, done }: { options: ConfirmOptions; done: (value: boolean) => void }) {
  return (
    <Dialog.Root open onOpenChange={(open) => { if (!open) done(false); }}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-[60] bg-black/65 backdrop-blur-sm" />
        <Dialog.Content
          data-testid="confirm-dialog"
          className="fixed left-1/2 top-1/2 z-[61] w-[calc(100vw-2rem)] max-w-md -translate-x-1/2 -translate-y-1/2 rounded-2xl border border-line bg-surface p-5 shadow-2xl outline-none"
        >
          <Dialog.Title className="text-base font-semibold text-ink">{options.title}</Dialog.Title>
          {options.description ? (
            <Dialog.Description className="mt-2 text-sm leading-6 text-muted">{options.description}</Dialog.Description>
          ) : null}
          <div className="mt-5 flex justify-end gap-2">
            <button type="button" className="btn btn-secondary min-h-10 px-4 text-sm" onClick={() => done(false)}>
              {options.cancelLabel ?? t("Huỷ")}
            </button>
            <button
              type="button"
              autoFocus
              className={cn("btn min-h-10 px-4 text-sm", options.danger ? "btn-danger" : "btn-primary")}
              onClick={() => done(true)}
            >
              {options.confirmLabel ?? t("Đồng ý")}
            </button>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

function PromptBody({ options, done }: { options: PromptOptions; done: (value: string | null) => void }) {
  const [value, setValue] = useState(options.defaultValue ?? "");
  const inputId = useId();
  const submit = () => {
    const text = value.trim();
    if (!text) return;
    done(text);
  };
  return (
    <Dialog.Root open onOpenChange={(open) => { if (!open) done(null); }}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-[60] bg-black/65 backdrop-blur-sm" />
        <Dialog.Content
          data-testid="prompt-dialog"
          className="fixed left-1/2 top-1/2 z-[61] w-[calc(100vw-2rem)] max-w-md -translate-x-1/2 -translate-y-1/2 rounded-2xl border border-line bg-surface p-5 shadow-2xl outline-none"
        >
          <Dialog.Title className="text-base font-semibold text-ink">{options.title}</Dialog.Title>
          <form
            className="mt-3"
            onSubmit={(event) => { event.preventDefault(); submit(); }}
          >
            {options.label ? (
              <label htmlFor={inputId} className="mb-1 block text-xs font-medium text-muted">{options.label}</label>
            ) : null}
            {options.multiline ? (
              <textarea
                id={inputId}
                className="input min-h-24 py-2 text-sm"
                value={value}
                placeholder={options.placeholder}
                onChange={(event) => setValue(event.target.value)}
                autoFocus
              />
            ) : (
              <input
                id={inputId}
                className="input min-h-10 text-sm"
                value={value}
                placeholder={options.placeholder}
                onChange={(event) => setValue(event.target.value)}
                autoFocus
              />
            )}
            <div className="mt-4 flex justify-end gap-2">
              <button type="button" className="btn btn-secondary min-h-10 px-4 text-sm" onClick={() => done(null)}>
                {t("Huỷ")}
              </button>
              <button type="submit" className="btn btn-primary min-h-10 px-4 text-sm" disabled={!value.trim()}>
                {options.confirmLabel ?? t("Lưu")}
              </button>
            </div>
          </form>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}

/**
 * Promise-based confirm/prompt on top of the design system.
 *
 * The app used window.confirm/alert/prompt in 18 places: they block the whole
 * tab, ignore the theme, cannot be translated by the app's own dictionary and
 * look nothing like the rest of the UI. These helpers keep the call sites just
 * as short (`if (!(await confirmAction(...))) return;`) while rendering a real
 * dialog.
 */
export function confirmAction(options: ConfirmOptions): Promise<boolean> {
  return shell((done) => <ConfirmBody options={options} done={done as (value: boolean) => void} />) as Promise<boolean>;
}

export function promptText(options: PromptOptions): Promise<string | null> {
  return shell((done) => <PromptBody options={options} done={done as (value: string | null) => void} />) as Promise<string | null>;
}
