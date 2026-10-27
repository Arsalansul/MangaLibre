"use client";

import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { ArrowLeft, ArrowRight, Gem, Search } from "lucide-react";
import { useMutation, useQuery, useQueryClient } from "react-query";
import { Header } from "@/components/header";
import { fetchAdminWallet, fetchMe, grantAdminLibra, searchUsers } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { AdminUser, WalletTransaction } from "@/types/types";
import styles from "./wallet.module.css";

const PAGE_SIZE = 20;

function operationLabel(item: WalletTransaction) {
  if (item.kind === "reading_reward") return `Награда за главу ${item.details.chapter_number ?? item.reference_id}`;
  if (item.kind === "adjustment" && item.details.reason) return `Начисление: ${item.details.reason}`;
  return ({ payment: "Покупка Либр", purchase: "Покупка в магазине", refund: "Возврат", bonus: "Бонус", adjustment: "Корректировка" } as Record<string, string>)[item.kind] ?? item.kind;
}

export default function AdminWalletPage() {
  const router = useRouter();
  const queryClient = useQueryClient();
  const { user, isAuthenticated, loadFromStorage, setUser } = useAuth();
  const [authReady, setAuthReady] = useState(false);
  const [query, setQuery] = useState("");
  const [submitted, setSubmitted] = useState("");
  const [selected, setSelected] = useState<AdminUser | null>(null);
  const [page, setPage] = useState(0);
  const [amount, setAmount] = useState("500");
  const [reason, setReason] = useState("Тестирование магазина рамок");

  useEffect(() => { loadFromStorage(); setAuthReady(true); }, [loadFromStorage]);
  useEffect(() => { if (authReady && !isAuthenticated) router.replace("/login?next=%2Fadmin%2Fwallet"); }, [authReady, isAuthenticated, router]);
  useEffect(() => { if (user && !user.is_admin) router.replace("/"); }, [router, user]);
  useEffect(() => {
    if (!isAuthenticated || user) return;
    void fetchMe().then(setUser).catch(() => router.replace("/login?next=%2Fadmin%2Fwallet"));
  }, [isAuthenticated, router, setUser, user]);

  const users = useQuery(["admin-wallet-users", submitted], () => searchUsers(submitted), {
    enabled: Boolean(user?.is_admin && submitted),
    retry: false,
  });
  const wallet = useQuery(
    ["admin-wallet", selected?.id, page],
    () => fetchAdminWallet(selected!.id, page * PAGE_SIZE, PAGE_SIZE),
    { enabled: Boolean(user?.is_admin && selected), keepPreviousData: true, retry: false },
  );
  const grant = useMutation(
    () => grantAdminLibra(selected!.id, Number(amount), reason.trim()),
    {
      onSuccess: (updated) => {
        setPage(0);
        queryClient.setQueryData(["admin-wallet", selected?.id, 0], updated);
      },
    },
  );

  if (!isAuthenticated || !user) return <main className={styles.state}>Проверяем доступ…</main>;
  if (!user.is_admin) return null;

  const history = wallet.data?.history;
  const hasNext = Boolean(history && history.offset + history.items.length < history.total);

  return <div className="min-h-screen"><Header /><main className={styles.page}>
    <header className={styles.heading}><div><span>Администрирование · Либры</span><h1>Операции пользователей</h1><p>Проверяйте журнал и начисляйте бонусные Либры для поддержки и тестирования.</p></div><Gem aria-hidden /></header>

    <section className={styles.workspace}>
      <aside className={styles.searchPanel}>
        <form onSubmit={(event) => { event.preventDefault(); setSubmitted(query.trim()); setSelected(null); setPage(0); }}>
          <label htmlFor="wallet-user-search">Имя пользователя</label>
          <div><input id="wallet-user-search" value={query} onChange={(event) => setQuery(event.target.value)} placeholder="Начните вводить имя" /><button type="submit" disabled={!query.trim()} aria-label="Найти пользователя"><Search /></button></div>
        </form>
        {users.isFetching && <p className={styles.hint}>Ищем…</p>}
        {users.isError && <p className={styles.error}>Не удалось выполнить поиск.</p>}
        {users.data && <ul className={styles.users}>{users.data.map((candidate) => <li key={candidate.id}><button type="button" data-selected={selected?.id === candidate.id} onClick={() => { setSelected(candidate); setPage(0); }}><strong>{candidate.username}</strong><span>#{candidate.id}{candidate.is_admin ? " · админ" : ""}</span></button></li>)}</ul>}
      </aside>

      <section className={styles.ledger} aria-live="polite">
        {!selected ? <div className={styles.empty}><strong>Выберите пользователя</strong><p>Поиск выполняется только после нажатия кнопки — запросов на каждый введённый символ нет.</p></div>
        : wallet.isLoading && !wallet.data ? <div className={styles.empty}>Загружаем кошелёк…</div>
        : wallet.isError || !wallet.data ? <div className={styles.empty}><strong>Кошелёк недоступен</strong><button type="button" onClick={() => wallet.refetch()}>Повторить</button></div>
        : <><div className={styles.summary}><div><span>Пользователь</span><strong>{wallet.data.username}</strong><small>#{wallet.data.user_id}</small></div><div><span>Общий баланс</span><strong>{wallet.data.balance}</strong><small>Либры</small></div><dl><div><dt>Заработано</dt><dd>{wallet.data.earned}</dd></div><div><dt>Куплено</dt><dd>{wallet.data.purchased}</dd></div><div><dt>Бонусы</dt><dd>{wallet.data.bonus}</dd></div></dl></div>
          <form className={styles.grant} onSubmit={(event) => { event.preventDefault(); grant.mutate(); }}><div><label htmlFor="libra-grant-amount">Начислить Либры</label><input id="libra-grant-amount" type="number" min="1" max="10000" value={amount} onChange={(event) => setAmount(event.target.value)} required /></div><div><label htmlFor="libra-grant-reason">Причина</label><input id="libra-grant-reason" value={reason} onChange={(event) => setReason(event.target.value)} minLength={3} maxLength={240} required /></div><button className="btn btn-primary" disabled={grant.isLoading || !amount || Number(amount) < 1 || !reason.trim()}>{grant.isLoading ? "Начисляем…" : "Начислить"}</button>{grant.isSuccess && <p className={styles.success} role="status">Либры начислены и добавлены в журнал.</p>}{grant.isError && <p className={styles.error} role="alert">Не удалось начислить Либры.</p>}</form>
          <div className={styles.historyHead}><div><h2>История</h2><p>{history?.total ?? 0} операций · по {PAGE_SIZE} на странице</p></div><nav aria-label="Страницы истории"><button type="button" onClick={() => setPage((value) => value - 1)} disabled={page === 0 || wallet.isFetching}><ArrowLeft />Назад</button><span>{page + 1}</span><button type="button" onClick={() => setPage((value) => value + 1)} disabled={!hasNext || wallet.isFetching}>Далее<ArrowRight /></button></nav></div>
          {!history?.items.length ? <div className={styles.empty}>Операций пока нет.</div> : <ol className={styles.operations}>{history.items.map((item) => <li key={item.id}><div><strong>{operationLabel(item)}</strong><span>{item.details.title ?? `${item.reference_type} · ${item.reference_id}`}</span><time dateTime={item.created_at}>{new Intl.DateTimeFormat("ru-RU", { dateStyle: "medium", timeStyle: "short" }).format(new Date(item.created_at))}</time></div><div><strong data-positive={item.amount > 0}>{item.amount > 0 ? "+" : ""}{item.amount}</strong><span>Баланс: {item.balance_after}</span></div></li>)}</ol>}</>}
      </section>
    </section>
  </main></div>;
}
