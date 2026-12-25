import { useQuery } from "react-query";
import { Flame } from "lucide-react";
import { fetchReadingStreak } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { useUiLocale } from "@/stores/ui-locale";
import styles from "./reading-streak.module.css";

export function ReadingStreak() {
  const userId = useAuth((state) => state.user?.id);
  const ru = useUiLocale((state) => state.locale === "ru");
  const { data } = useQuery(["reading-streak", userId], fetchReadingStreak, {
    enabled: !!userId,
    staleTime: 0,
    refetchInterval: () => {
      const now = new Date();
      return Date.UTC(now.getUTCFullYear(), now.getUTCMonth(), now.getUTCDate() + 1) - now.getTime() + 1000;
    },
  });
  if (!userId || !data) return null;

  const { current, best, today_index: today, week } = data;
  const labels = ru ? "Пн Вт Ср Чт Пт Сб Вс" : "Mo Tu We Th Fr Sa Su";
  const plural = new Intl.PluralRules(ru ? "ru" : "en").select(current);
  const days = ru ? (plural === "one" ? "день" : plural === "few" ? "дня" : "дней") : current === 1 ? "day" : "days";
  const hint = week[today]
    ? (ru ? "Сегодня зачтено. Продолжайте завтра!" : "Today counts. Keep going tomorrow!")
    : current
      ? (ru ? "Дочитайте главу сегодня, чтобы сохранить серию." : "Finish a chapter today to keep your streak.")
      : (ru ? "Дочитайте главу, чтобы начать серию." : "Finish a chapter to start a streak.");

  return <section className={styles.strip} aria-label={ru ? "Серия чтения" : "Reading streak"}>
    <div>
      <h2><Flame size={22} aria-hidden />{current} {days} {ru ? "подряд" : "in a row"}</h2>
      <p>{hint}</p>
    </div>
    <div className={styles.calendar}>
      <div>{ru ? "Рекорд" : "Best"} · {best}<span>UTC</span></div>
      <ol>{week.map((done, index) => <li key={index} aria-current={today === index ? "date" : undefined}>
        {labels.split(" ")[index]}
        <b data-done={done}>{done ? "✓" : index === today ? "○" : "–"}</b>
      </li>)}</ol>
    </div>
  </section>;
}
