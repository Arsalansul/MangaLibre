"use client";

import { useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { CheckCircle2, ExternalLink, Link2, Send, Unlink } from "lucide-react";
import { useMutation, useQuery, useQueryClient } from "react-query";
import { Header } from "@/components/header";
import {
  fetchExternalAccounts,
  fetchMe,
  startTelegramAccountLink,
  startVkAccountLink,
  unlinkExternalAccount,
} from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { localize, useUiLocale } from "@/stores/ui-locale";
import type { ExternalAccountProvider } from "@/types/types";

export default function ProfilePage() {
  const router = useRouter();
  const queryClient = useQueryClient();
  const { isAuthenticated, user, loadFromStorage, logout } = useAuth();
  const locale = useUiLocale((state) => state.locale);
  const l = (ru: string, en: string) => localize(locale, ru, en);
  const [telegramPending, setTelegramPending] = useState(false);
  const [actionError, setActionError] = useState("");
  const [callbackState, setCallbackState] = useState<string | null>(null);

  useEffect(() => { loadFromStorage(); }, [loadFromStorage]);
  useEffect(() => {
    const url = new URL(window.location.href);
    const external = url.searchParams.get("external");
    if (!external) return;
    setCallbackState(external);
    url.searchParams.delete("external");
    window.history.replaceState({}, "", `${url.pathname}${url.search}${url.hash}`);
  }, []);

  const { data: me } = useQuery("me", fetchMe, { enabled: isAuthenticated });
  const externalQuery = useQuery("external-accounts", fetchExternalAccounts, {
    enabled: isAuthenticated,
    refetchInterval: telegramPending ? 2500 : false,
    onSuccess: (data) => {
      if (telegramPending && data.accounts.some((account) => account.provider === "telegram")) {
        setTelegramPending(false);
      }
    },
  });

  const displayUser = me ?? user;
  const accounts = useMemo(
    () => new Map(externalQuery.data?.accounts.map((account) => [account.provider, account]) ?? []),
    [externalQuery.data],
  );

  const telegramLink = useMutation(startTelegramAccountLink, {
    onMutate: () => setActionError(""),
    onSuccess: ({ url }) => {
      setTelegramPending(true);
      window.open(url, "_blank", "noopener,noreferrer");
    },
    onError: () => setActionError(l("Не удалось создать ссылку Telegram. Попробуйте ещё раз.", "Could not create a Telegram link. Please try again.")),
  });
  const vkLink = useMutation(startVkAccountLink, {
    onMutate: () => setActionError(""),
    onSuccess: ({ url }) => { window.location.assign(url); },
    onError: () => setActionError(l("Не удалось начать подключение VK. Попробуйте ещё раз.", "Could not start VK linking. Please try again.")),
  });
  const unlink = useMutation((provider: ExternalAccountProvider) => unlinkExternalAccount(provider), {
    onMutate: () => setActionError(""),
    onSuccess: () => queryClient.invalidateQueries("external-accounts"),
    onError: () => setActionError(l("Не удалось отключить аккаунт. Попробуйте ещё раз.", "Could not disconnect the account. Please try again.")),
  });

  const callbackMessage = callbackState === "vk-success"
    ? l("VK успешно привязан.", "VK has been linked.")
    : callbackState?.startsWith("vk-")
      ? l("Не удалось привязать VK. Запустите подключение ещё раз.", "VK could not be linked. Start the connection again.")
      : "";

  useEffect(() => {
    if (callbackState) queryClient.invalidateQueries("external-accounts");
  }, [callbackState, queryClient]);

  if (!isAuthenticated) {
    return (
      <div className="min-h-screen">
        <Header />
        <main className="mx-auto max-w-md px-4 py-12 text-center text-muted-foreground">
          <p className="mb-2">{l("Войдите, чтобы увидеть профиль", "Sign in to view your profile")}</p>
          <a href="/login?next=%2Fprofile" className="text-[var(--link)] text-sm">{l("Войти", "Sign in")} →</a>
        </main>
      </div>
    );
  }

  const providerRow = (provider: ExternalAccountProvider, title: string, description: string, enabled: boolean) => {
    const account = accounts.get(provider);
    const busy = provider === "telegram" ? telegramLink.isLoading : vkLink.isLoading;
    return (
      <li className="grid gap-4 border-t border-border py-5 first:border-t-0 first:pt-0 last:pb-0 sm:grid-cols-[minmax(0,1fr)_auto] sm:items-center">
        <div className="flex min-w-0 gap-3">
          <span className="mt-0.5 flex h-10 w-10 shrink-0 items-center justify-center border border-border bg-[#111613] text-sm font-bold" aria-hidden="true">
            {provider === "telegram" ? <Send className="h-4 w-4" /> : "VK"}
          </span>
          <div className="min-w-0">
            <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
              <h3 className="text-base font-semibold">{title}</h3>
              {account && <span className="inline-flex items-center gap-1 text-xs font-medium text-[var(--success)]"><CheckCircle2 className="h-3.5 w-3.5" />{l("Подключён", "Connected")}</span>}
            </div>
            <p className="mt-1 max-w-xl text-sm leading-6 text-muted-foreground">
              {account ? account.display_name || (account.username ? `@${account.username}` : l("Аккаунт подтверждён", "Account verified")) : description}
            </p>
            {provider === "telegram" && telegramPending && !account && (
              <p className="mt-2 text-sm text-[#d8b875]" role="status">{l("Ожидаем подтверждение в боте…", "Waiting for confirmation in the bot…")}</p>
            )}
          </div>
        </div>
        {account ? (
          <button className="btn btn-secondary inline-flex min-h-11 items-center justify-center gap-2 text-sm" onClick={() => unlink.mutate(provider)} disabled={unlink.isLoading}>
            <Unlink className="h-4 w-4" />{l("Отключить", "Disconnect")}
          </button>
        ) : (
          <button
            className="btn btn-secondary inline-flex min-h-11 items-center justify-center gap-2 text-sm"
            onClick={() => provider === "telegram" ? telegramLink.mutate() : vkLink.mutate()}
            disabled={!enabled || busy}
            title={!enabled ? l("Интеграция ещё не настроена администратором", "The integration has not been configured yet") : undefined}
          >
            {provider === "telegram" ? <ExternalLink className="h-4 w-4" /> : <Link2 className="h-4 w-4" />}
            {!enabled ? l("Скоро", "Coming soon") : busy ? l("Открываем…", "Opening…") : l("Подключить", "Connect")}
          </button>
        )}
      </li>
    );
  };

  return (
    <div className="min-h-screen">
      <Header />
      <main className="mx-auto max-w-3xl px-4 py-8 sm:py-12">
        <h1 className="text-3xl font-bold sm:text-4xl">{l("Профиль", "Profile")}</h1>

        <section className="mt-7 border-y border-border py-6" aria-labelledby="profile-account-heading">
          <div className="flex items-center gap-4">
            <div className="flex h-16 w-16 shrink-0 items-center justify-center bg-primary/20 text-2xl font-bold text-[var(--link)]">
              {displayUser?.username?.[0]?.toUpperCase() ?? "?"}
            </div>
            <div className="min-w-0">
              <h2 id="profile-account-heading" className="truncate text-xl font-bold">{displayUser?.username}</h2>
              <p className="truncate text-sm text-muted-foreground">{displayUser?.email}</p>
              <p className="mt-1 text-sm text-muted-foreground">{l("Рейтинг", "Rating")}: <span className="font-medium text-foreground">{displayUser?.rating ?? 0}</span></p>
            </div>
          </div>
        </section>

        <section className="mt-10" aria-labelledby="linked-accounts-heading">
          <h2 id="linked-accounts-heading" className="text-2xl font-bold">{l("Связанные аккаунты", "Linked accounts")}</h2>
          <p className="mt-2 max-w-2xl text-sm leading-6 text-muted-foreground">
            {l("Подключите аккаунты, через которые позже можно будет подтвердить подписку на команды переводчиков.", "Connect the accounts that can later verify your subscriptions to translation teams.")}
          </p>
          {(callbackMessage || actionError) && (
            <div className={`mt-5 border px-4 py-3 text-sm ${callbackState === "vk-success" && !actionError ? "border-[#47785b] text-[var(--success)]" : "border-[var(--danger-strong)] text-[var(--danger)]"}`} role="status">
              {actionError || callbackMessage}
            </div>
          )}
          <ul className="mt-6 border-y border-border py-5">
            {providerRow("telegram", "Telegram", l("Подтверждение проходит в личном диалоге с ботом MangaLibre.", "Verification happens in a private chat with the MangaLibre bot."), externalQuery.data?.telegram_enabled ?? false)}
            {providerRow("vk", "VK ID", l("MangaLibre получит только подтверждённый идентификатор и имя профиля.", "MangaLibre receives only your verified identifier and profile name."), externalQuery.data?.vk_enabled ?? false)}
          </ul>
        </section>

        <button className="btn btn-secondary mt-10" onClick={() => { logout(); router.push("/"); }}>
          {l("Выйти", "Sign out")}
        </button>
      </main>
    </div>
  );
}
