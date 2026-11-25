import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { LogOut, ShieldCheck, Trash2, UserPlus } from "lucide-react";

import { changePassword, createUser, deleteUser, listUsers, logout } from "../../lib/api";
import type { Role } from "../../lib/api";
import { t } from "../../lib/i18n";
import { useToast } from "../../lib/toast";
import { useSession } from "./useSession";

/**
 * Accounts, in the one place a person goes looking for them.
 *
 * Inside the LAN this page is the only way to create the first owner account
 * (the API is there, but nobody should have to curl it), and outside the LAN it
 * is where the owner administers readers.
 */
export function AccountCard() {
  const toast = useToast();
  const queryClient = useQueryClient();
  const { session, isOwner } = useSession();
  const [name, setName] = useState("");
  const [password, setPassword] = useState("");
  const [role, setRole] = useState<Role>("reader");
  const [current, setCurrent] = useState("");
  const [next, setNext] = useState("");

  const people = useQuery({ queryKey: ["users"], queryFn: listUsers, enabled: isOwner });

  const refresh = async () => {
    await queryClient.invalidateQueries({ queryKey: ["users"] });
    await queryClient.invalidateQueries({ queryKey: ["session"] });
  };

  const add = useMutation({
    mutationFn: () => createUser(name.trim(), password, role),
    onSuccess: async (data) => {
      setName("");
      setPassword("");
      queryClient.setQueryData(["users"], { users: data.users, configured: true });
      await refresh();
      toast.success(t("Đã tạo tài khoản."));
    },
    onError: (error: Error) => toast.error(error.message),
  });

  const remove = useMutation({
    mutationFn: (id: string) => deleteUser(id),
    onSuccess: async (data) => {
      queryClient.setQueryData(["users"], { users: data.users, configured: true });
      await refresh();
    },
    onError: (error: Error) => toast.error(error.message),
  });

  const change = useMutation({
    mutationFn: () => changePassword(current, next),
    onSuccess: async () => {
      setCurrent("");
      setNext("");
      toast.success(t("Đã đổi mật khẩu. Hãy đăng nhập lại."));
      await refresh();
    },
    onError: (error: Error) => toast.error(error.message),
  });

  const signOut = useMutation({
    mutationFn: logout,
    onSuccess: async () => {
      await refresh();
      toast.success(t("Đã đăng xuất."));
    },
  });

  const lanOwner = session?.lan && !session?.user;

  return (
    <section className="rounded-2xl border border-line bg-surface p-4">
      <h2 className="flex items-center gap-2 text-sm font-semibold text-ink">
        <ShieldCheck className="h-4 w-4 text-accent" /> {t("Tài khoản")}
      </h2>
      <p className="mt-1 text-xs text-muted">
        {lanOwner
          ? t("Bạn là chủ máy vì truy cập từ mạng LAN — không cần đăng nhập. Tạo tài khoản để dùng khi ở ngoài mạng.")
          : session?.user
            ? `${t("Đang đăng nhập")}: ${session.user.name} (${session.user.role})`
            : t("Chế độ chỉ đọc: xem và nghe được, không đổi được cấu hình hay tạo job.")}
      </p>

      {isOwner ? (
        <div className="mt-4 space-y-3">
          <form
            className="flex flex-wrap items-end gap-2"
            onSubmit={(event) => {
              event.preventDefault();
              add.mutate();
            }}
          >
            <label className="flex flex-col gap-1 text-xs text-muted">
              {t("Tên đăng nhập")}
              <input
                className="focus-ring w-40 rounded-lg border border-line bg-surface-2 px-2 py-1.5 text-sm text-ink"
                value={name}
                onChange={(event) => setName(event.target.value)}
                required
              />
            </label>
            <label className="flex flex-col gap-1 text-xs text-muted">
              {t("Mật khẩu")}
              <input
                className="focus-ring w-40 rounded-lg border border-line bg-surface-2 px-2 py-1.5 text-sm text-ink"
                type="password"
                value={password}
                onChange={(event) => setPassword(event.target.value)}
                minLength={6}
                required
              />
            </label>
            <label className="flex flex-col gap-1 text-xs text-muted">
              {t("Vai trò")}
              <select
                className="focus-ring rounded-lg border border-line bg-surface-2 px-2 py-1.5 text-sm text-ink"
                value={role}
                onChange={(event) => setRole(event.target.value as Role)}
              >
                <option value="reader">{t("Chỉ đọc")}</option>
                <option value="owner">{t("Chủ")}</option>
              </select>
            </label>
            <button
              type="submit"
              className="focus-ring flex items-center gap-1 rounded-lg bg-accent px-3 py-2 text-xs font-medium text-accent-ink disabled:opacity-60"
              disabled={add.isPending}
            >
              <UserPlus className="h-3.5 w-3.5" /> {t("Tạo")}
            </button>
          </form>

          <ul className="divide-y divide-line text-sm">
            {(people.data?.users ?? []).map((user) => (
              <li key={user.id} className="flex items-center justify-between gap-2 py-2">
                <span className="min-w-0 truncate text-ink">
                  {user.name} <span className="text-xs text-faint">({user.role})</span>
                </span>
                <button
                  type="button"
                  className="focus-ring rounded-lg p-1.5 text-muted hover:bg-surface-2 hover:text-danger"
                  aria-label={`${t("Xoá")} ${user.name}`}
                  onClick={() => remove.mutate(user.id)}
                >
                  <Trash2 className="h-4 w-4" />
                </button>
              </li>
            ))}
            {people.data && !(people.data.users ?? []).length ? (
              <li className="py-2 text-xs text-faint">{t("Chưa có tài khoản nào.")}</li>
            ) : null}
          </ul>
        </div>
      ) : null}

      {session?.user ? (
        <form
          className="mt-4 flex flex-wrap items-end gap-2"
          onSubmit={(event) => {
            event.preventDefault();
            change.mutate();
          }}
        >
          <label className="flex flex-col gap-1 text-xs text-muted">
            {t("Mật khẩu hiện tại")}
            <input
              className="focus-ring w-40 rounded-lg border border-line bg-surface-2 px-2 py-1.5 text-sm text-ink"
              type="password"
              value={current}
              onChange={(event) => setCurrent(event.target.value)}
              required
            />
          </label>
          <label className="flex flex-col gap-1 text-xs text-muted">
            {t("Mật khẩu mới")}
            <input
              className="focus-ring w-40 rounded-lg border border-line bg-surface-2 px-2 py-1.5 text-sm text-ink"
              type="password"
              value={next}
              onChange={(event) => setNext(event.target.value)}
              minLength={6}
              required
            />
          </label>
          <button
            type="submit"
            className="focus-ring rounded-lg border border-line px-3 py-2 text-xs text-muted hover:text-ink disabled:opacity-60"
            disabled={change.isPending}
          >
            {t("Đổi mật khẩu")}
          </button>
          <button
            type="button"
            className="focus-ring flex items-center gap-1 rounded-lg border border-line px-3 py-2 text-xs text-muted hover:text-ink"
            onClick={() => signOut.mutate()}
          >
            <LogOut className="h-3.5 w-3.5" /> {t("Đăng xuất")}
          </button>
        </form>
      ) : null}
    </section>
  );
}
