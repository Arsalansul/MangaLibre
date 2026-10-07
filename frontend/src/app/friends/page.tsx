"use client";

import Link from "next/link";
import { FormEvent, ReactNode, useEffect, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "react-query";
import { ArrowRight, BookOpen, Check, Search, UserPlus, X } from "lucide-react";
import { Header } from "@/components/header";
import { useAuth } from "@/lib/auth";
import {
  acceptFriendRequest,
  cancelFriendRequest,
  fetchFriends,
  fetchFriendRequests,
  fetchFriendSummary,
  removeFriend,
  searchReaders,
  sendFriendRequest,
} from "@/lib/api";
import { localize, useUiLocale } from "@/stores/ui-locale";
import type { FriendUserCard } from "@/types/types";
import styles from "./friends.module.css";

function ReaderAvatar({ user }: { user: FriendUserCard }) {
  return user.avatar
    ? <img className={styles.avatar} src={user.avatar} alt="" />
    : <span className={styles.avatarFallback} aria-hidden="true">{user.username[0]?.toUpperCase()}</span>;
}

function ReaderIdentity({ user, className, children }: { user: FriendUserCard; className?: string; children?: ReactNode }) {
  const content = <><ReaderAvatar user={user} />{children ?? <strong>{user.username}</strong>}</>;
  return user.is_public
    ? <Link className={className} href={`/user/${encodeURIComponent(user.username)}`}>{content}</Link>
    : <span className={className}>{content}</span>;
}

export default function FriendsPage() {
  const locale = useUiLocale((state) => state.locale);
  const l = (ru: string, en: string) => localize(locale, ru, en);
  const { isAuthenticated } = useAuth();
  const client = useQueryClient();
  const [input, setInput] = useState("");
  const [query, setQuery] = useState("");
  const [notice, setNotice] = useState<{ text: string; kind: "success" | "error" } | null>(null);
  const friends = useQuery("friends", fetchFriends, { enabled: isAuthenticated, retry: false });
  const requests = useQuery("friend-requests", fetchFriendRequests, { enabled: isAuthenticated, retry: false });
  const summary = useQuery("friend-summary", fetchFriendSummary, { enabled: isAuthenticated, retry: false });
  const search = useQuery(["reader-search", query], ({ signal }) => searchReaders(query, signal), {
    enabled: isAuthenticated && query.length >= 2,
    retry: false,
  });

  useEffect(() => {
    const timer = window.setTimeout(() => setQuery(input.trim()), 300);
    return () => window.clearTimeout(timer);
  }, [input]);

  const refresh = () => {
    client.invalidateQueries("friends");
    client.invalidateQueries("friend-requests");
    client.invalidateQueries("friend-summary");
    client.invalidateQueries("reader-search");
  };
  const action = useMutation(
    async ({ kind, username }: { kind: "send" | "accept" | "decline" | "cancel" | "remove"; username: string }) => {
      if (kind === "send") return sendFriendRequest(username);
      if (kind === "accept") return acceptFriendRequest(username);
      if (kind === "remove") return removeFriend(username);
      return cancelFriendRequest(username);
    },
    {
      onSuccess: (_, variables) => {
        const messages = {
          send: l("Заявка отправлена.", "Request sent."),
          accept: l("Теперь вы друзья.", "You are now friends."),
          decline: l("Заявка отклонена.", "Request declined."),
          cancel: l("Заявка отменена.", "Request cancelled."),
          remove: l("Друг удалён.", "Friend removed."),
        };
        setNotice({ text: messages[variables.kind], kind: "success" });
        refresh();
      },
      onError: () => setNotice({ text: l("Не удалось выполнить действие. Попробуйте ещё раз.", "Could not complete the action. Try again."), kind: "error" }),
    },
  );
  const submit = (event: FormEvent) => { event.preventDefault(); setQuery(input.trim()); };
  const n = (value: number) => new Intl.NumberFormat(locale === "ru" ? "ru-RU" : "en-US").format(value);
  const remove = (username: string) => {
    if (window.confirm(l(`Удалить ${username} из друзей?`, `Remove ${username} from your friends?`))) action.mutate({ kind: "remove", username });
  };
  if (!isAuthenticated) return <div className="min-h-screen"><Header /><main className={`${styles.page} ${styles.signedOut}`}><h1>{l("Ваш читательский круг", "Your reading circle")}</h1><p>{l("Войдите, чтобы находить друзей и сравнивать читательские вкусы.", "Sign in to find friends and compare reading tastes.")}</p><Link className="btn btn-primary" href="/login?next=%2Ffriends">{l("Войти", "Sign in")}</Link></main></div>;

  const loading = friends.isLoading || requests.isLoading || summary.isLoading;
  const failed = friends.isError || requests.isError || summary.isError;
  const incoming = requests.data?.incoming ?? [];
  const outgoing = requests.data?.outgoing ?? [];

  return <div className="min-h-screen"><Header /><main className={styles.page}>
    <header className={styles.intro}>
      <div><h1>{l("Читательский круг", "Reading circle")}</h1><p>{l("Люди, с которыми хочется сверять книжные полки, а не ленту новостей.", "People whose shelves you want to compare, without another social feed.")}</p></div>
      <dl><div><dt>{l("Друзей", "Friends")}</dt><dd>{summary.data ? n(summary.data.friends_count) : "—"}</dd></div><div><dt>{l("Заявок", "Requests")}</dt><dd>{summary.data ? n(summary.data.incoming_count) : "—"}</dd></div></dl>
    </header>

    <section className={styles.searchSection} aria-labelledby="find-reader">
      <div><h2 id="find-reader">{l("Найти читателя", "Find a reader")}</h2><p>{l("Поиск по имени пользователя", "Search by username")}</p></div>
      <form onSubmit={submit}><Search aria-hidden="true" /><input value={input} onChange={(event) => setInput(event.target.value)} placeholder={l("Введите имя", "Enter a username")} aria-label={l("Имя пользователя", "Username")} /><button type="submit" disabled={input.trim().length < 2}>{l("Найти", "Find")}</button></form>
      <div className={styles.results} aria-live="polite">
        {query.length >= 2 && search.isLoading && <p className={styles.state}>{l("Ищем читателей…", "Searching readers…")}</p>}
        {search.isError && <p className={styles.error}>{l("Поиск не загрузился. Измените запрос или повторите позже.", "Search did not load. Change the query or try later.")}</p>}
        {search.data?.length === 0 && <p className={styles.state}>{l("Читатель с таким именем не найден.", "No reader with that username was found.")}</p>}
        {search.data?.map((item) => <div className={styles.searchResult} key={item.user.username}><ReaderIdentity className={styles.readerIdentityLink} user={item.user} />{item.relationship === "none" && <button className="btn btn-primary" disabled={action.isLoading} onClick={() => action.mutate({ kind: "send", username: item.user.username })}><UserPlus aria-hidden="true" />{l("Добавить", "Add")}</button>}{item.relationship === "incoming" && <button className="btn btn-primary" disabled={action.isLoading} onClick={() => action.mutate({ kind: "accept", username: item.user.username })}><Check aria-hidden="true" />{l("Принять", "Accept")}</button>}{item.relationship === "outgoing" && <span>{l("Заявка отправлена", "Request sent")}</span>}{item.relationship === "friends" && <Link href={`/friends/compare/${encodeURIComponent(item.user.username)}`}>{l("Сравнить", "Compare")} <ArrowRight aria-hidden="true" /></Link>}</div>)}
      </div>
    </section>

    <div className={`${styles.announcer} ${notice?.kind === "error" ? styles.announcerError : ""}`} aria-live="polite" role={notice?.kind === "error" ? "alert" : "status"}>{notice?.text}</div>
    {loading && <div className={styles.loading} role="status" aria-label={l("Загружаем друзей", "Loading friends")}><i /><i /><i /></div>}
    {failed && !loading && <section className={styles.errorPanel}><h2>{l("Круг не открылся", "The circle did not open")}</h2><p>{l("Не удалось загрузить друзей и заявки.", "Friends and requests could not be loaded.")}</p><button className="btn btn-secondary" onClick={() => refresh()}>{l("Повторить", "Try again")}</button></section>}

    {!loading && !failed && <>
      {incoming.length > 0 && <section className={styles.incoming} aria-labelledby="incoming-title"><div><h2 id="incoming-title">{l("Хотят читать вместе", "Want to read together")}</h2><p>{l("Входящие заявки", "Incoming requests")}</p></div><ul>{incoming.map(({ user }) => <li key={user.username}><ReaderIdentity user={user} className={styles.requestIdentity} /><div><button disabled={action.isLoading} onClick={() => action.mutate({ kind: "accept", username: user.username })}><Check aria-hidden="true" />{l("Принять", "Accept")}</button><button disabled={action.isLoading} onClick={() => action.mutate({ kind: "decline", username: user.username })}><X aria-hidden="true" />{l("Отклонить", "Decline")}</button></div></li>)}</ul></section>}

      <div className={styles.circleGrid}>
        <section className={styles.friendList} aria-labelledby="friends-title"><div className={styles.sectionHead}><h2 id="friends-title">{l("Ваши друзья", "Your friends")}</h2><span>{n(friends.data?.length ?? 0)}</span></div>
          {!friends.data?.length ? <div className={styles.empty}><h3>{l("Здесь пока тихо", "It is quiet here")}</h3><p>{l("Найдите знакомого по имени — его читательский профиль появится здесь после принятия заявки.", "Find someone by username. Their reading profile will appear here after they accept.")}</p></div>
          : <ul>{friends.data.map(({ user, snapshot }) => <li key={user.username}><ReaderIdentity className={styles.friendIdentity} user={user}><><span className={styles.identityAvatar}><ReaderAvatar user={user} /></span><span><strong>{user.username}</strong><small>{snapshot.favorite_genre ?? l("Жанры скрыты", "Genres hidden")}</small></span></></ReaderIdentity><dl><div><dt>{l("Глав", "Chapters")}</dt><dd>{snapshot.chapters_read == null ? l("Скрыто", "Hidden") : n(snapshot.chapters_read)}</dd></div><div><dt>{l("В библиотеке", "In library")}</dt><dd>{snapshot.titles_in_library == null ? l("Скрыто", "Hidden") : n(snapshot.titles_in_library)}</dd></div></dl><div className={styles.rowActions}>{user.can_view_library && <Link href={`/user/${encodeURIComponent(user.username)}/library`}><BookOpen aria-hidden="true" />{l("Библиотека", "Library")}</Link>}<Link href={`/friends/compare/${encodeURIComponent(user.username)}`}>{l("Сравнить", "Compare")} <ArrowRight aria-hidden="true" /></Link><details className={styles.moreMenu}><summary aria-label={l(`Действия с ${user.username}`, `Actions for ${user.username}`)}>•••</summary><div><button disabled={action.isLoading} onClick={() => remove(user.username)}>{l("Удалить из друзей", "Remove friend")}</button></div></details></div></li>)}</ul>}
        </section>
        <aside className={styles.compareNote}><h2>{l("Что у вас общего?", "What do you share?")}</h2><p>{l("Сравнение покажет пересечения библиотек, любимые жанры и читательский ритм — только то, что каждый разрешил видеть.", "Comparison shows shared library titles, favorite genres, and reading rhythm—only what each reader chose to share.")}</p>{friends.data?.[0] && <Link href={`/friends/compare/${encodeURIComponent(friends.data[0].user.username)}`}>{l("Начать сравнение", "Start comparing")} <ArrowRight aria-hidden="true" /></Link>}</aside>
      </div>

      {outgoing.length > 0 && <section className={styles.outgoing}><div className={styles.sectionHead}><h2>{l("Ожидают ответа", "Waiting for a reply")}</h2><span>{outgoing.length}</span></div><ul>{outgoing.map(({ user }) => <li key={user.username}><ReaderIdentity user={user} className={styles.requestIdentity} /><button disabled={action.isLoading} onClick={() => action.mutate({ kind: "cancel", username: user.username })}>{l("Отменить заявку", "Cancel request")}</button></li>)}</ul></section>}
    </>}
  </main></div>;
}
