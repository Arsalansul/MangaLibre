"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { fetchMe } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { TeamMembership } from "@/types/types";

export type TeamAccess =
  | { state: "checking" }
  | { state: "denied" }
  | { state: "granted"; membership: TeamMembership | null };

/**
 * Same gate as admin/sources: hydrate the session, bounce a guest to the login
 * page and anybody else to the front page. Membership lives only in
 * `user.teams`, so the check has to wait for /api/users/me to answer.
 */
export function useTeamAccess(slug: string, returnTo: string): TeamAccess {
  const router = useRouter();
  const { user, isAuthenticated, loadFromStorage, setUser } = useAuth();
  const [authReady, setAuthReady] = useState(false);
  const [meFailed, setMeFailed] = useState(false);

  useEffect(() => { loadFromStorage(); setAuthReady(true); }, [loadFromStorage]);

  useEffect(() => {
    if (authReady && !isAuthenticated) router.replace(`/login?next=${encodeURIComponent(returnTo)}`);
  }, [authReady, isAuthenticated, returnTo, router]);

  // A separate tab has its own in-memory Zustand state; hydrate here instead of
  // hoping the header fetched the user first.
  useEffect(() => {
    if (!isAuthenticated || user) return;
    void fetchMe().then(setUser).catch(() => setMeFailed(true));
  }, [isAuthenticated, setUser, user]);

  const membership = user?.teams?.find((team) => team.slug === slug) ?? null;
  const allowed = !!user && (!!membership || user.is_admin);

  useEffect(() => {
    if (user && !allowed) router.replace("/");
  }, [allowed, router, user]);

  if (meFailed) return { state: "denied" };
  if (!isAuthenticated || !user) return { state: "checking" };
  if (!allowed) return { state: "denied" };
  return { state: "granted", membership };
}
