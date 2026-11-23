/** The session, shared by the shell, the login page and the route guards. */
import { useQuery } from "@tanstack/react-query";

import { getSession } from "../../lib/api";

export function useSession() {
  const query = useQuery({ queryKey: ["session"], queryFn: getSession, staleTime: 60_000, retry: 0 });
  return {
    session: query.data,
    role: query.data?.role ?? "reader",
    /** Writes need this: anything else is a reader. */
    isOwner: (query.data?.role ?? "reader") === "owner",
    isLoading: query.isLoading,
    refetch: query.refetch,
  };
}
