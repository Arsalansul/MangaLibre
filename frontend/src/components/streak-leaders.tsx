import Link from "next/link";
import { Trophy } from "lucide-react";
import { useQuery } from "react-query";
import { fetchStreakLeaders } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useUiLocale } from "@/stores/ui-locale";
import styles from "./streak-leaders.module.css";

export function StreakLeaders() {
  const ru = useUiLocale((state) => state.locale === "ru");
  const userId = useAuth((state) => state.user?.id);
  const { data, isError, refetch } = useQuery(["streak-leaders", userId], fetchStreakLeaders, {
    staleTime: 0,
    cacheTime: 0,
    refetchInterval: 300_000,
  });
  const title = ru ? "Лидеры по сериям чтения" : "Reading streak leaders";
  const showSettings = userId && !data?.some((row) => row.is_me);

  return <section className={styles.section} aria-labelledby="streak-leaders">
    <div className={styles.intro}>
      <h2 id="streak-leaders">{title}</h2>
      <p>{ru ? "Десять самых длинных серий, которые продолжаются сегодня. При равном числе дней место общее." : "The ten longest active streaks. Readers with equal streaks share a rank."}</p>
      <p>{ru ? "Для участия откройте профиль и включите показ активности." : "Make your profile and reading activity public to join."}</p>
      {showSettings && <Link href="/profile#privacy-title">{ru ? "Настройки профиля" : "Profile settings"} →</Link>}
    </div>
    {isError ? <div role="status">{ru ? "Рейтинг недоступен. " : "Leaderboard unavailable. "}
      <button onClick={() => void refetch()}>{ru ? "Повторить" : "Retry"}</button></div>
      : !data ? <p role="status">{ru ? "Загружаем рейтинг…" : "Loading leaderboard…"}</p>
      : !data.length ? <p className={styles.empty}>{ru ? "Пока нет активных серий. Дочитайте главу и откройте счёт." : "No active streaks yet. Finish a chapter to start one."}</p>
      : <table aria-labelledby="streak-leaders">
        <thead><tr><th scope="col">№</th><th scope="col">{ru ? "Читатель" : "Reader"}</th><th scope="col">{ru ? "Дней подряд" : "Days in a row"}</th></tr></thead>
        <tbody>{data.map((row, index) => (
          <tr key={row.username} data-me={row.is_me} data-extra={index === 10}>
            <td>{row.place}</td>
            <th scope="row"><div className={styles.name}>
              {row.place === 1 && <Trophy aria-hidden size={16} />}
              <Link href={`/user/${encodeURIComponent(row.username)}`} title={row.username}>{row.username}</Link>
              {row.is_me && <span>{ru ? "Вы" : "You"}</span>}
            </div></th>
            <td>{row.days}</td>
          </tr>
        ))}</tbody>
      </table>}
  </section>;
}
