/** The session, shared by the shell, the login page and the route guards. */
import { useQuery } from "@tanstack/react-query";

import { getSession } from "../../lib/api";

export function useSession() {
  const query = useQuery({ queryKey: ["session"], queryFn: getSession, staleTime: 60_000, retry: 0 });
  // Until the server says otherwise, assume the owner: that is what the app did
  // before accounts existed, and an unreachable /api/auth/me (offline, first
  // paint, a static preview) must not hide the app's own pages. The server is
  // still the gate — guessing "owner" here grants nothing.
  const role = query.data?.role ?? "owner";
  return {
    session: query.data,
    role,
    isOwner: role === "owner",
    isLoading: query.isLoading,
    refetch: query.refetch,
  };
}
