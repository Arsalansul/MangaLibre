"use client";

import { useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { Header } from "@/components/header";
import {
  fetchGenres,
  fetchMe,
  fetchRecommendationPreferences,
  updateRecommendationPreferences,
} from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { localize, useUiLocale } from "@/stores/ui-locale";
import type { VocabularyEntry } from "@/types/types";
import styles from "./recommendations.module.css";

type Step = "genres" | "tags";

export default function RecommendationOnboardingPage() {
  const router = useRouter();
  const locale = useUiLocale((state) => state.locale);
  const setUser = useAuth((state) => state.setUser);
  const l = (ru: string, en: string) => localize(locale, ru, en);
  const [step, setStep] = useState<Step>("genres");
  const [entries, setEntries] = useState<VocabularyEntry[]>([]);
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [loading, setLoading] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    if (!localStorage.getItem("access_token")) {
      router.replace(`/login?next=${encodeURIComponent("/onboarding/recommendations")}`);
      return;
    }
    let cancelled = false;
    Promise.all([fetchGenres(), fetchRecommendationPreferences()])
      .then(([vocabulary, preferences]) => {
        if (cancelled) return;
        setEntries(vocabulary.filter((entry) => entry.count > 0));
        setSelected(new Set(preferences.genre_ids));
      })
      .catch(() => { if (!cancelled) setError(l("Не удалось загрузить варианты.", "Could not load the choices.")); })
      .finally(() => { if (!cancelled) setLoading(false); });
    return () => { cancelled = true; };
  }, [router]);

  const genres = useMemo(() => entries
    .filter((entry) => entry.kind === "genre")
    .sort((a, b) => b.count - a.count)
    .slice(0, 20), [entries]);
  const tags = useMemo(() => entries
    .filter((entry) => entry.kind === "tag")
    .sort((a, b) => b.count - a.count)
    .slice(0, 30), [entries]);
  const selectedGenres = genres.filter((entry) => selected.has(entry.id)).length;

  const toggle = (id: number) => {
    setError(null);
    setSelected((current) => {
      const next = new Set(current);
      if (next.has(id)) next.delete(id);
      else if (next.size < 12) next.add(id);
      return next;
    });
  };

  const finish = async (ids: number[]) => {
    setSaving(true);
    setError(null);
    try {
      await updateRecommendationPreferences(ids);
      setUser(await fetchMe());
      router.replace(getSafeNext());
    } catch {
      setError(l("Не удалось сохранить вкус. Попробуйте ещё раз.", "Could not save your taste. Try again."));
      setSaving(false);
    }
  };

  const advance = () => {
    if (selectedGenres < 3) {
      setError(l("Выберите хотя бы три жанра.", "Choose at least three genres."));
      return;
    }
    setError(null);
    setStep("tags");
  };

  const choices = step === "genres" ? genres : tags;

  return <div className={styles.page}>
    <Header />
    <main className={styles.shell}>
      <section className={styles.paper} aria-labelledby="taste-title">
        <div className={styles.folio} aria-hidden="true">{step === "genres" ? "01" : "02"} / 02</div>
        <div className={styles.intro}>
          <p className={styles.eyebrow}>{l("Настроим вашу полку", "Shape your shelf")}</p>
          <h1 id="taste-title">{step === "genres"
            ? l("Какие истории вам близки?", "Which stories draw you in?")
            : l("Добавим несколько деталей", "Add a few finer details")}</h1>
          <p>{step === "genres"
            ? l("Выберите минимум три жанра. Это даст рекомендациям отправную точку — дальше они будут меняться вместе с вашей библиотекой и оценками.", "Choose at least three genres. This gives recommendations a starting point; your library and ratings will refine it later.")
            : l("Темы необязательны, но помогут отличить просто фэнтези от именно вашей следующей истории.", "Themes are optional, but they help distinguish generic fantasy from your next story.")}</p>
        </div>

        <div className={styles.rule} />
        {loading ? <div className={styles.loading} aria-live="polite">{l("Открываем каталог…", "Opening the catalogue…")}</div> :
          <fieldset className={styles.choices} disabled={saving}>
            <legend className="sr-only">{step === "genres" ? l("Жанры", "Genres") : l("Темы", "Themes")}</legend>
            {choices.map((entry) => {
              const active = selected.has(entry.id);
              const label = (locale === "ru" ? entry.name_ru : entry.name_en) || entry.name;
              return <button key={entry.id} type="button" aria-pressed={active} className={active ? styles.choiceActive : styles.choice} onClick={() => toggle(entry.id)}>
                <span>{label}</span><small>{entry.count}</small>
              </button>;
            })}
          </fieldset>}

        <div className={styles.footer}>
          <div className={styles.status} aria-live="polite">
            {error || (step === "genres"
              ? l(`Выбрано жанров: ${selectedGenres} из минимум 3`, `${selectedGenres} genres selected; 3 required`)
              : l(`Всего выбрано: ${selected.size} из 12`, `${selected.size} of 12 selected`))}
          </div>
          <div className={styles.actions}>
            <button type="button" className={styles.skip} disabled={saving} onClick={() => void finish([])}>{l("Пропустить", "Skip")}</button>
            {step === "tags"
              ? <button type="button" className={styles.back} disabled={saving} onClick={() => setStep("genres")}>{l("Назад", "Back")}</button>
              : null}
            <button type="button" className={styles.primary} disabled={loading || saving} onClick={step === "genres" ? advance : () => void finish([...selected])}>
              {saving ? l("Сохраняем…", "Saving…") : step === "genres" ? l("Продолжить", "Continue") : l("Собрать мою полку", "Build my shelf")}
            </button>
          </div>
        </div>
      </section>
      <aside className={styles.margin} aria-hidden="true">
        <span>MangaLibre</span><i />
        <p>{l("Ваши ответы можно изменить позже.", "You can change these choices later.")}</p>
      </aside>
    </main>
  </div>;
}

function getSafeNext() {
  if (typeof window === "undefined") return "/";
  const next = new URLSearchParams(window.location.search).get("next");
  return next?.startsWith("/") && !next.startsWith("//") ? next : "/";
}
