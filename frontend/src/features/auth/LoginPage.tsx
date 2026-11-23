import { useState } from "react";
import { useQueryClient } from "@tanstack/react-query";
import { useNavigate } from "react-router-dom";
import { LogIn } from "lucide-react";

import { login } from "../../lib/api";
import { t } from "../../lib/i18n";

/** Only used outside the LAN: inside the house the app already knows you. */
export function LoginPage() {
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    setBusy(true);
    setError("");
    try {
      await login(name.trim(), password);
      await queryClient.invalidateQueries();
      navigate("/library", { replace: true });
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : t("Không đăng nhập được."));
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="mx-auto flex min-h-[70vh] w-full max-w-sm flex-col justify-center gap-4 p-6">
      <h1 className="flex items-center gap-2 text-lg font-semibold text-ink">
        <LogIn className="h-5 w-5 text-accent" /> {t("Đăng nhập")}
      </h1>
      <p className="text-sm text-muted">
        {t("Máy trong nhà (LAN) không cần đăng nhập. Trang này dành cho khi bạn truy cập từ ngoài mạng.")}
      </p>
      <form className="flex flex-col gap-3" onSubmit={submit}>
        <label className="flex flex-col gap-1 text-sm text-muted">
          {t("Tên đăng nhập")}
          <input
            className="focus-ring rounded-lg border border-line bg-surface px-3 py-2 text-ink"
            value={name}
            autoComplete="username"
            onChange={(event) => setName(event.target.value)}
            required
          />
        </label>
        <label className="flex flex-col gap-1 text-sm text-muted">
          {t("Mật khẩu")}
          <input
            className="focus-ring rounded-lg border border-line bg-surface px-3 py-2 text-ink"
            type="password"
            value={password}
            autoComplete="current-password"
            onChange={(event) => setPassword(event.target.value)}
            required
          />
        </label>
        {error ? <p className="text-sm text-danger">{error}</p> : null}
        <button
          type="submit"
          disabled={busy}
          className="focus-ring rounded-lg bg-accent px-3 py-2 text-sm font-medium text-accent-ink disabled:opacity-60"
        >
          {busy ? t("Đang đăng nhập…") : t("Đăng nhập")}
        </button>
      </form>
    </div>
  );
}
