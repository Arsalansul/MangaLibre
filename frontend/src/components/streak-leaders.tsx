import Link from "next/link";
import { useRef, useState } from "react";
import { Flame, Info, Trophy, X } from "lucide-react";
import { useQuery } from "react-query";
import { fetchStreakLeaders } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useUiLocale } from "@/stores/ui-locale";
import { FramedAvatar } from "./framed-avatar";
import styles from "./streak-leaders.module.css";

type Rows = Awaited<ReturnType<typeof fetchStreakLeaders>>;

export function StreakLeaders() {
  const ru = useUiLocale((state) => state.locale === "ru");
  const userId = useAuth((state) => state.user?.id);
  const dialog = useRef<HTMLDialogElement>(null);
  const [offset, setOffset] = useState<number | null>(null);
  const preview = useQuery(["streak-leaders", userId], () => fetchStreakLeaders(), {
    staleTime: 0, cacheTime: 0, refetchInterval: 300_000,
  });
  const full = useQuery(["streak-leaders", userId, offset], () => fetchStreakLeaders(offset ?? 0), {
    enabled: offset !== null, cacheTime: 0,
  });
  const top = preview.data?.slice(0, 5) ?? [];
  const me = preview.data?.slice(5).find((row) => row.is_me);
  if (me) top.push(me);
  const title = ru ? "Лидеры чтения" : "Reading leaders";
  const rules = ru ? "Считаем дни подряд с дочитанной главой по UTC. При равной серии место общее." : "Finish a chapter each day (UTC). Equal streaks share a rank.";
  const join = ru ? "Для участия откройте профиль и включите показ активности." : "Make your profile and activity public to join.";
  const empty = ru ? "Дочитайте главу и начните первую серию." : "Finish a chapter to start the first streak.";
  const settings = userId && !preview.data?.some(row => row.is_me) &&
    <Link href="/profile#privacy-title">{ru ? "Настройки профиля" : "Profile settings"} →</Link>;

  function list(query: typeof preview, rows: Rows, start = 0) {
    if (query.isError) return <button onClick={() => void query.refetch()}>{ru ? "Загрузить рейтинг заново" : "Retry loading rankings"}</button>;
    if (!query.data) return <p role="status">{ru ? "Загружаем рейтинг…" : "Loading rankings…"}</p>;
    if (!rows.length) return <p>{start ? (ru ? "Список закончился" : "No more readers") : empty}</p>;
    return <table aria-label={title}>
      <thead><tr><th>№</th><th>{ru ? "Читатель" : "Reader"}</th><th>{ru ? "Дней подряд" : "Days in a row"}</th></tr></thead>
      <tbody>{rows.map((row) => (
        <tr key={row.username} data-me={row.is_me} data-place={row.place}>
          <td>{row.place}</td>
          <th scope="row"><Link href={`/user/${encodeURIComponent(row.username)}`} title={row.username} onClick={() => dialog.current?.close()}>
            <FramedAvatar compact src={row.avatar} fallback={row.username.slice(0, 1).toUpperCase()} className={styles.avatar} />
            <span>{row.username}</span>
            {row.is_me && <small>{ru ? "Вы" : "You"}</small>}
          </Link></th>
          <td>{row.days} <Flame size={15} aria-hidden /></td>
        </tr>
      ))}</tbody>
    </table>;
  }

  return <section className={styles.section} aria-labelledby="streak-leaders" data-short={top.length < 3}>
    <header>
      <h2 id="streak-leaders"><Trophy size={21} aria-hidden />{title}</h2>
      <button aria-label={ru ? "Правила рейтинга" : "Ranking rules"} onClick={() => {
        setOffset(0); dialog.current?.showModal();
      }}><Info size={18} /></button>
    </header>
    {list(preview, top)}
    {top.length < 3 && preview.data && <div className={styles.note}><p>{join}</p>{settings}</div>}
    <button className={styles.more} onClick={() => { setOffset(0); dialog.current?.showModal(); }}>
      {ru ? "Весь рейтинг" : "Full leaderboard"} <span aria-hidden>→</span>
    </button>
    <dialog ref={dialog} aria-labelledby="full-leaders" onClose={() => setOffset(null)}>
      <header><h2 id="full-leaders">{title}</h2>
        <button aria-label={ru ? "Закрыть" : "Close"} onClick={() => dialog.current?.close()}><X size={20} /></button>
      </header>
      <p>{rules} {join}</p>{settings}
      <div className={styles.scroll} key={offset}>{list(full, full.data?.slice(0, 20) ?? [], offset ?? 0)}</div>
      {offset !== null && (offset > 0 || (full.data?.length ?? 0) > 20) && <footer>
        <button disabled={!offset} onClick={() => setOffset(offset - 20)}>← {ru ? "Назад" : "Back"}</button>
        <span>{offset / 20 + 1}</span>
        <button disabled={(full.data?.length ?? 0) <= 20} onClick={() => setOffset(offset + 20)}>{ru ? "Далее" : "Next"} →</button>
      </footer>}
    </dialog>
  </section>;
}
