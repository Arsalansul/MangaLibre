"use client";

import { useAuth } from "@/lib/auth";

/**
 * Membership is the whole permission model for teams, so the public page asks
 * exactly this question before offering anything a reader should not see.
 */
export function useIsTeamMember(slug: string) {
  const user = useAuth((state) => state.user);
  return !!user?.teams?.some((team) => team.slug === slug);
}
