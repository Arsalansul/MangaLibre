"use client";

import { useState } from "react";
import Link from "next/link";
import { BookOpen } from "lucide-react";
import { fetchTeamTitles } from "@/lib/api";
import { TitleCard } from "@/components/title-card";
import { useIsTeamMember } from "@/components/team-membership";
import { localize, useUiLocale } from "@/stores/ui-locale";
import type { Title } from "@/types/types";

interface TeamTitlesProps {
  slug: string;
  initialItems: Title[];
  total: number;
  perPage: number;
  classes: { moreRow: string; moreButton: string; error: string; empty: string; emptyAction: string };
}

export function TeamTitles({ slug, initialItems, total, perPage, classes }: TeamTitlesProps) {
  const locale = useUiLocale((state) => state.locale);
  const l = (ru: string, en: string) => localize(locale, ru, en);
  const isMember = useIsTeamMember(slug);
  const [items, setItems] = useState(initialItems);
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(false);
  const [failed, setFailed] = useState(false);

  const hasMore = items.length < total;

  const loadMore = async () => {
    if (loading) return;
    setLoading(true);
    setFailed(false);
    try {
      const next = page + 1;
      const data = await fetchTeamTitles(slug, next, perPage);
      const seen = new Set(items.map((title) => title.id));
      setItems([...items, ...data.items.filter((title) => !seen.has(title.id))]);
      setPage(next);
    } catch {
      setFailed(true);
    } finally {
      setLoading(false);
    }
  };

  // A team that just joined lands here first; the panel offers the next step
  // instead of reporting emptiness.
  if (!items.length) {
    return (
      <div className={classes.empty}>
        <BookOpen size={36} strokeWidth={1.25} aria-hidden="true" />
        <h3>{l("Пока ни одной главы", "No chapters yet")}</h3>
        <p>
          {l(
            "Как только команда выложит первую главу, тайтлы появятся здесь.",
            "As soon as the team publishes its first chapter, its titles will appear here.",
          )}
        </p>
        {isMember && (
          <Link href={`/team/${slug}/uploads`} className={`btn btn-primary ${classes.emptyAction}`}>
            {l("Загрузить первую главу", "Upload the first chapter")}
          </Link>
        )}
      </div>
    );
  }

  return (
    <>
      <div className="grid grid-cols-2 gap-x-4 gap-y-8 sm:grid-cols-3 xl:grid-cols-4 xl:gap-x-5 xl:gap-y-10">
        {items.map((title) => (
          <TitleCard key={title.id} title={title} />
        ))}
      </div>

      {failed && (
        <div className={classes.error} role="alert">
          <span>{l("Не удалось загрузить следующую страницу.", "Could not load the next page.")}</span>
          <button type="button" className={`btn btn-secondary ${classes.moreButton}`} onClick={loadMore}>
            {l("Повторить", "Retry")}
          </button>
        </div>
      )}

      {hasMore && !failed && (
        <div className={classes.moreRow}>
          <button type="button" className={`btn btn-secondary ${classes.moreButton}`} disabled={loading} onClick={loadMore}>
            {loading ? l("Загружаем…", "Loading…") : l("Показать ещё", "Show more")}
          </button>
        </div>
      )}
    </>
  );
}
