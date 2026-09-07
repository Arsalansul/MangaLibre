"use client";

import Link from "next/link";
import { Upload } from "lucide-react";
import { localize, useUiLocale } from "@/stores/ui-locale";
import { useIsTeamMember } from "@/components/team-membership";

/** A shortcut into the workspace, shown to the team itself and to nobody else. */
export function TeamMemberLink({ slug, className }: { slug: string; className: string }) {
  const locale = useUiLocale((state) => state.locale);
  const isMember = useIsTeamMember(slug);

  if (!isMember) return null;

  return (
    <Link href={`/team/${slug}/uploads`} className={className}>
      <Upload className="h-4 w-4" aria-hidden="true" />
      {localize(locale, "Загрузки команды", "Team uploads")}
    </Link>
  );
}
