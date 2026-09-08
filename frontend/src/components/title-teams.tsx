"use client";

import Link from "next/link";
import type { TitleTeam } from "@/types/types";
import { TeamVerifiedBadge } from "@/components/team-verified-badge";
import { localize, useUiLocale } from "@/stores/ui-locale";

/**
 * Who translated this, and the way to their page.
 *
 * A team hosts its work here in exchange for being found, and the title page is
 * where a reader actually lands -- so this is the one place the link has to be.
 * Only teams publishing on this site appear: an outside source carries its
 * scanlator as a string with no page behind it.
 *
 * No chapter counts here, deliberately. With one they read as a second copy of
 * the translation picker sitting a few pixels away -- and a worse copy, since
 * these count across every language while the picker counts within the one on
 * screen. This row answers "who", the picker answers "which".
 */
export function TitleTeams({ teams }: { teams: TitleTeam[] }) {
  const locale = useUiLocale((state) => state.locale);
  const l = (ru: string, en: string) => localize(locale, ru, en);
  if (!teams.length) return null;

  return (
    <div className="mb-5">
      <h3 className="mb-2 font-medium">{l("Переводят", "Translated by")}</h3>
      <div className="flex flex-wrap gap-2">
        {teams.map((team) => (
          <Link
            key={team.slug}
            href={`/team/${team.slug}`}
            className="inline-flex items-center gap-2 rounded-md border border-[#d2c3a8]/25 bg-[#151715] py-1.5 pl-1.5 pr-3 text-[#cfc4b0] transition-colors hover:border-[#a33734]/70 hover:text-[#eee6d8] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#d78a80]"
          >
            <span className="flex h-6 w-6 shrink-0 items-center justify-center overflow-hidden rounded-full bg-[#2b2d29] text-[11px] font-semibold text-[#a8a08f]">
              {team.avatar_url
                ? <img src={team.avatar_url} alt="" className="h-full w-full object-cover" />
                : <span aria-hidden>{team.name.trim().charAt(0).toUpperCase() || "?"}</span>}
            </span>
            <span className="text-sm font-medium">{team.name}</span>
            {team.is_verified && <TeamVerifiedBadge className="h-3.5 w-3.5 text-[#d78a80]" />}
          </Link>
        ))}
      </div>
    </div>
  );
}
