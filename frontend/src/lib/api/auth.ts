/** Who is asking: LAN owner, a logged-in account, or an anonymous reader. */
import { request } from "./http";

export type Role = "owner" | "reader";

export type SessionUser = { id: string; name: string; role: Role; created_at?: number | null };

export type Session = {
  user: SessionUser | null;
  role: Role;
  /** True when the request came from the home network (no password needed). */
  lan: boolean;
  /** False until the first account exists: the app is still LAN-only. */
  configured: boolean;
};

export function getSession() {
  return request<Session>("/api/auth/me");
}

export function login(name: string, password: string) {
  return request<Session>("/api/auth/login", { method: "POST", body: JSON.stringify({ name, password }) });
}

export function logout() {
  return request<{ ok: boolean }>("/api/auth/logout", { method: "POST" });
}

export function changePassword(current: string, password: string) {
  return request<{ ok: boolean }>("/api/auth/password", {
    method: "POST",
    body: JSON.stringify({ current, password }),
  });
}

export function listUsers() {
  return request<{ users: SessionUser[]; configured: boolean }>("/api/admin/users");
}

export function createUser(name: string, password: string, role: Role = "reader") {
  return request<{ user: SessionUser; users: SessionUser[] }>("/api/admin/users", {
    method: "POST",
    body: JSON.stringify({ name, password, role }),
  });
}

export function deleteUser(id: string) {
  return request<{ users: SessionUser[] }>(`/api/admin/users/${encodeURIComponent(id)}`, { method: "DELETE" });
}
