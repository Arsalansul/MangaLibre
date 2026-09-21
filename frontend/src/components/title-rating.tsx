"use client";

import { useEffect, useState } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { Star, X } from "lucide-react";
import { useMutation, useQuery, useQueryClient } from "react-query";
import { fetchRatingSummary, fetchUserRating, rateTitle } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { localize, useUiLocale } from "@/stores/ui-locale";
import { AuthPromptDialog } from "@/components/auth-prompt-dialog";
import type { RatingSummary, UserRating } from "@/types/types";

export function TitleRating({ titleId, initialAverage, initialVotes, seedSource, seedSourceUrl, actionLabel, onRated }: { titleId: number; initialAverage: number; initialVotes: number; seedSource?: string | null; seedSourceUrl?: string | null; actionLabel?: string; onRated?: (score: number) => void }) {
  const { isAuthenticated } = useAuth();
  const locale = useUiLocale((state) => state.locale);
  const l = (ru: string, en: string) => localize(locale, ru, en);
  const queryClient = useQueryClient();
  const [ratingOpen, setRatingOpen] = useState(false);
  const [authOpen, setAuthOpen] = useState(false);
  const [hovered, setHovered] = useState<number | null>(null);
  const [saved, setSaved] = useState(false);
  const { data: summary } = useQuery(["rating", titleId], () => fetchRatingSummary(titleId), { initialData: { title_id: titleId, average_score: initialVotes ? initialAverage : null, total_votes: initialVotes }, staleTime: 30_000 });
  const { data: userRating } = useQuery(["user-rating", titleId], () => fetchUserRating(titleId), { enabled: isAuthenticated && ratingOpen, staleTime: 30_000 });
  const selected = userRating?.score ?? 0;

  useEffect(() => { if (!ratingOpen) { setHovered(null); setSaved(false); } }, [ratingOpen]);

  const mutation = useMutation((score: number) => rateTitle(titleId, score), {
    onSuccess: (next, score) => {
      queryClient.setQueryData<RatingSummary>(["rating", titleId], next);
      queryClient.setQueryData<UserRating>(["user-rating", titleId], { title_id: titleId, score: next.user_score ?? score });
      setSaved(true);
      setRatingOpen(false);
      onRated?.(next.user_score ?? score);
    },
  });

  const openRating = () => {
    if (!isAuthenticated) return setAuthOpen(true);
    setRatingOpen(true);
  };
  const average = summary?.average_score;
  const votes = summary?.total_votes ?? 0;

  return (
    <>
      <div>
      <button type="button" className={actionLabel ? "btn btn-primary" : "group flex items-center gap-3 text-left"} onClick={openRating} aria-label={l("Оценить тайтл", "Rate title")}>
        {actionLabel ? actionLabel : <>
        <span className="flex items-center gap-1"><Star className="h-5 w-5 fill-[#d5a62c] text-[#d5a62c] transition-transform group-hover:-rotate-6" /><span className="text-xl font-bold tabular-nums text-[#e8c45f]">{votes > 0 && average != null ? average.toFixed(1) : "—"}</span><span className="text-sm text-muted-foreground">/ 10</span></span>
        <span className="text-sm text-muted-foreground">{votes > 0 ? `(${votes} ${l("оценок", "ratings")})` : l("Оценок пока нет", "No ratings yet")}</span>
        </>}
      </button>
      {!actionLabel && seedSource && <p className="mt-1 text-[11px] leading-4 text-muted-foreground/70" title={l(`Рейтинг был инициализирован данными ${seedSource} и обновляется оценками пользователей MangaLibre`, `The rating was initialized with ${seedSource} data and is updated by MangaLibre readers`)}>
        {l("Начальные данные:", "Initial data:")} {seedSourceUrl ? <a href={seedSourceUrl} target="_blank" rel="noreferrer" className="underline decoration-transparent underline-offset-2 transition-colors hover:text-muted-foreground hover:decoration-current" onClick={(event) => event.stopPropagation()}>{seedSource}</a> : seedSource}
      </p>}
      </div>

      <Dialog.Root open={ratingOpen} onOpenChange={setRatingOpen}>
        <Dialog.Portal>
          <Dialog.Overlay className="fixed inset-0 z-[90] bg-black/75 backdrop-blur-[2px] data-[state=open]:animate-in data-[state=closed]:animate-out data-[state=closed]:fade-out data-[state=open]:fade-in" />
          <Dialog.Content className="fixed left-1/2 top-1/2 z-[100] w-[calc(100%-2rem)] max-w-2xl -translate-x-1/2 -translate-y-1/2 border border-border bg-[#151a17] shadow-2xl focus:outline-none">
            <div className="flex items-start justify-between border-b border-border px-6 py-5 sm:px-8"><div><Dialog.Title className="text-2xl font-semibold">{l("Ваша оценка", "Your rating")}</Dialog.Title><Dialog.Description className="mt-1 text-sm text-muted-foreground">{l("Выберите одну из десяти звёзд. Оценка сохранится сразу.", "Choose one of ten stars. Your rating saves instantly.")}</Dialog.Description></div><Dialog.Close className="p-1 text-muted-foreground hover:text-foreground" aria-label={l("Закрыть", "Close")}><X className="h-5 w-5" /></Dialog.Close></div>
            <div className="px-4 py-8 sm:px-8 sm:py-10">
              <div className="grid grid-cols-10 gap-1 sm:gap-3" role="radiogroup" aria-label={l("Оценка от 1 до 10", "Rating from 1 to 10")} onMouseLeave={() => setHovered(null)}>
                {Array.from({ length: 10 }, (_, index) => index + 1).map((score) => {
                  const active = score <= (hovered ?? selected);
                  return <button key={score} type="button" role="radio" aria-checked={selected === score} aria-label={`${score} / 10`} className="group/star flex min-w-0 flex-col items-center gap-2 py-2 text-xs tabular-nums text-muted-foreground" onMouseEnter={() => setHovered(score)} onFocus={() => setHovered(score)} onBlur={() => setHovered(null)} onClick={() => mutation.mutate(score)} disabled={mutation.isLoading}><Star className={`h-6 w-6 transition-[transform,color,fill] duration-150 sm:h-8 sm:w-8 ${active ? "scale-110 fill-[#d5a62c] text-[#d5a62c]" : "text-[#565851] group-hover/star:text-[#d5a62c]"}`} /><span>{score}</span></button>;
                })}
              </div>
              <div className="mt-5 min-h-6 text-center text-sm" aria-live="polite">{mutation.isLoading ? <span className="text-muted-foreground">{l("Сохраняем…", "Saving…")}</span> : mutation.isError ? <span className="text-red-300">{l("Не удалось сохранить. Попробуйте ещё раз.", "Could not save. Try again.")}</span> : saved ? <span className="text-[#8bc49b]">{l("Оценка сохранена", "Rating saved")}</span> : selected ? <span className="text-muted-foreground">{l("Ваша оценка", "Your rating")}: <strong className="text-foreground">{selected} / 10</strong></span> : <span className="text-muted-foreground">{l("Оценка ещё не выбрана", "No rating selected yet")}</span>}</div>
            </div>
          </Dialog.Content>
        </Dialog.Portal>
      </Dialog.Root>
      <AuthPromptDialog open={authOpen} onOpenChange={setAuthOpen} returnTo={`/title/${titleId}`} />
    </>
  );
}
