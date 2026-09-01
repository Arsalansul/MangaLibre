"use client";

import { useState } from "react";
import { Heart } from "lucide-react";
import { useMutation, useQuery, useQueryClient } from "react-query";
import { addFavorite, fetchFavoriteState, removeFavorite } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { localize, useUiLocale } from "@/stores/ui-locale";
import { AuthPromptDialog } from "@/components/auth-prompt-dialog";
import type { FavoriteState } from "@/types/types";

export function FavoriteButton({ titleId }: { titleId: number }) {
  const { isAuthenticated } = useAuth();
  const locale = useUiLocale((state) => state.locale);
  const l = (ru: string, en: string) => localize(locale, ru, en);
  const queryClient = useQueryClient();
  const [authOpen, setAuthOpen] = useState(false);
  const { data } = useQuery(["favorite", titleId], () => fetchFavoriteState(titleId), { enabled: isAuthenticated, staleTime: 30_000 });
  const isFavorite = data?.is_favorite ?? false;

  const mutation = useMutation(
    () => isFavorite ? removeFavorite(titleId).then(() => ({ title_id: titleId, is_favorite: false })) : addFavorite(titleId),
    {
      onMutate: async () => {
        await queryClient.cancelQueries(["favorite", titleId]);
        const previous = queryClient.getQueryData<FavoriteState>(["favorite", titleId]);
        queryClient.setQueryData<FavoriteState>(["favorite", titleId], { title_id: titleId, is_favorite: !isFavorite });
        return { previous };
      },
      onError: (_error, _variables, context) => { queryClient.setQueryData(["favorite", titleId], context?.previous); },
      onSettled: () => {
        queryClient.invalidateQueries(["favorite", titleId]);
        queryClient.invalidateQueries("favorites");
      },
    },
  );

  const handleClick = () => {
    if (!isAuthenticated) return setAuthOpen(true);
    mutation.mutate();
  };

  return (
    <>
      <button type="button" className={`btn flex items-center gap-2 ${isFavorite ? "border border-[#8f3a32] bg-[#331c1a] text-[#f2b1a8]" : "btn-secondary"}`} onClick={handleClick} disabled={mutation.isLoading} aria-pressed={isFavorite}>
        <Heart className={`h-4 w-4 ${isFavorite ? "fill-current" : ""}`} aria-hidden="true" />
        <span>{isFavorite ? l("В любимом", "Favorite") : l("В любимое", "Add to favorites")}</span>
      </button>
      <AuthPromptDialog open={authOpen} onOpenChange={setAuthOpen} returnTo={`/title/${titleId}`} />
    </>
  );
}
