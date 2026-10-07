"use client";

import Link from "next/link";
import { useMutation, useQuery, useQueryClient } from "react-query";
import { Check, UserPlus, X } from "lucide-react";
import { useAuth } from "@/lib/auth";
import {
  acceptFriendRequest,
  cancelFriendRequest,
  fetchFriendRelationship,
  removeFriend,
  sendFriendRequest,
} from "@/lib/api";
import { localize, useUiLocale } from "@/stores/ui-locale";

export function FriendAction({ username }: { username: string }) {
  const locale = useUiLocale((state) => state.locale);
  const l = (ru: string, en: string) => localize(locale, ru, en);
  const { isAuthenticated, user } = useAuth();
  const client = useQueryClient();
  const key = ["friend-relationship", username];
  const relationship = useQuery(key, () => fetchFriendRelationship(username), {
    enabled: isAuthenticated && user?.username !== username,
    retry: false,
  });
  const mutate = useMutation(
    async (action: "send" | "accept" | "cancel" | "remove") => {
      if (action === "send") return sendFriendRequest(username);
      if (action === "accept") return acceptFriendRequest(username);
      if (action === "cancel") return cancelFriendRequest(username);
      return removeFriend(username);
    },
    {
      onSuccess: () => {
        client.invalidateQueries(key);
        client.invalidateQueries("friends");
        client.invalidateQueries("friend-requests");
        client.invalidateQueries("friend-summary");
      },
    },
  );
  const confirmRemove = () => {
    if (window.confirm(l(`Удалить ${username} из друзей?`, `Remove ${username} from your friends?`))) {
      mutate.mutate("remove");
    }
  };
  const mutationError = mutate.isError
    ? <p className="mt-2 text-sm text-[var(--danger)]" role="alert">{l("Не удалось изменить статус дружбы. Попробуйте ещё раз.", "Could not update the friendship. Try again.")}</p>
    : null;

  if (user?.username === username) return null;
  if (!isAuthenticated) return <Link className="btn btn-secondary" href={`/login?next=${encodeURIComponent(`/user/${username}`)}`}>{l("Войти, чтобы добавить", "Sign in to add")}</Link>;
  if (relationship.isLoading) return <button className="btn btn-secondary" disabled>{l("Проверяем…", "Checking…")}</button>;
  if (relationship.isError || !relationship.data) return <button className="btn btn-secondary" onClick={() => relationship.refetch()}>{l("Повторить", "Try again")}</button>;

  const status = relationship.data.relationship;
  if (status === "friends") return <div><div className="flex flex-wrap gap-2"><Link className="btn btn-primary" href={`/friends/compare/${encodeURIComponent(username)}`}>{l("Сравнить вкусы", "Compare tastes")}</Link><button className="btn btn-secondary" disabled={mutate.isLoading} onClick={confirmRemove}><X className="mr-2 inline h-4 w-4" />{l("Удалить из друзей", "Remove friend")}</button></div>{mutationError}</div>;
  if (status === "incoming") return <div><button className="btn btn-primary" disabled={mutate.isLoading} onClick={() => mutate.mutate("accept")}><Check className="mr-2 inline h-4 w-4" />{l("Принять заявку", "Accept request")}</button>{mutationError}</div>;
  if (status === "outgoing") return <div><button className="btn btn-secondary" disabled={mutate.isLoading} onClick={() => mutate.mutate("cancel")}><X className="mr-2 inline h-4 w-4" />{l("Отменить заявку", "Cancel request")}</button>{mutationError}</div>;
  return <div><button className="btn btn-primary" disabled={mutate.isLoading} onClick={() => mutate.mutate("send")}><UserPlus className="mr-2 inline h-4 w-4" />{l("Добавить в друзья", "Add friend")}</button>{mutationError}</div>;
}
