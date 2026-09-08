"use client";

import { useEffect, useRef, useState } from "react";
import { AlertTriangle, ArrowLeft, BookPlus, Search, X } from "lucide-react";
import { createTeamTitle, fetchExternalTitleDraft, lookupExternalTitles } from "@/lib/api";
import { titleCreateErrorMessage } from "@/components/team-uploads-strings";
import type { ExternalTitleCandidate, ExternalTitleDraft, Title } from "@/types/types";
import styles from "../app/team/[slug]/uploads/team-uploads.module.css";

const TYPES: Array<[string, string]> = [
  ["manga", "Манга"],
  ["manhwa", "Манхва"],
  ["manhua", "Маньхуа"],
];

const STATUSES: Array<[string, string]> = [
  ["ongoing", "Выходит"],
  ["completed", "Завершён"],
  ["hiatus", "Приостановлен"],
  ["cancelled", "Отменён"],
];

/** The form the team edits: the draft, flattened into what inputs hold. */
interface Fields {
  source: string | null;
  sourceId: string | null;
  title: string;
  russian: string;
  english: string;
  altTitles: string;
  description: string;
  type: string;
  status: string;
  year: string;
  genres: string[];
  isAdult: boolean;
  coverUrl: string | null;
}

const BLANK: Fields = {
  source: null,
  sourceId: null,
  title: "",
  russian: "",
  english: "",
  altTitles: "",
  description: "",
  type: "manga",
  status: "ongoing",
  year: "",
  genres: [],
  isAdult: false,
  coverUrl: null,
};

function fromDraft(draft: ExternalTitleDraft): Fields {
  return {
    source: draft.source,
    sourceId: draft.source_id,
    title: draft.title,
    russian: draft.localized_titles.ru ?? "",
    english: draft.localized_titles.en ?? "",
    altTitles: draft.alt_titles.join("\n"),
    description: draft.description,
    type: draft.type,
    status: draft.status,
    year: draft.year ? String(draft.year) : "",
    genres: draft.genres,
    isAdult: false,
    coverUrl: draft.cover_url,
  };
}

interface Props {
  slug: string;
  /** What the team typed into the site search before coming up empty. */
  initialQuery: string;
  onCreated: (title: Title) => void;
  onCancel: () => void;
}

/**
 * Bringing in a title this site has never carried.
 *
 * The catalogue is asked first and the team corrects what comes back, because a
 * blank form asking a translator for a description, a year and a genre list is
 * how titles end up with none of them. Nothing is read from that catalogue but
 * metadata and the cover.
 */
export function TeamTitleCreate({ slug, initialQuery, onCreated, onCancel }: Props) {
  const [step, setStep] = useState<"search" | "form">("search");
  const [query, setQuery] = useState(initialQuery);
  const [candidates, setCandidates] = useState<ExternalTitleCandidate[] | null>(null);
  const [searching, setSearching] = useState(false);
  const [loadingId, setLoadingId] = useState<string | null>(null);
  const [fields, setFields] = useState<Fields>(BLANK);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");
  const searchInput = useRef<HTMLInputElement>(null);

  useEffect(() => { searchInput.current?.focus(); }, []);

  const set = <K extends keyof Fields>(key: K, value: Fields[K]) =>
    setFields((current) => ({ ...current, [key]: value }));

  const search = async (event: React.FormEvent) => {
    event.preventDefault();
    const term = query.trim();
    if (term.length < 2) return;
    setError("");
    setSearching(true);
    try {
      setCandidates(await lookupExternalTitles(slug, term));
    } catch (lookupError) {
      setCandidates(null);
      setError(titleCreateErrorMessage(lookupError));
    } finally {
      setSearching(false);
    }
  };

  const choose = async (candidate: ExternalTitleCandidate) => {
    setError("");
    setLoadingId(candidate.source_id);
    try {
      setFields(fromDraft(await fetchExternalTitleDraft(slug, candidate.source_id)));
      setStep("form");
    } catch (draftError) {
      setError(titleCreateErrorMessage(draftError));
    } finally {
      setLoadingId(null);
    }
  };

  const byHand = () => {
    setError("");
    setFields({ ...BLANK, title: query.trim(), russian: query.trim() });
    setStep("form");
  };

  const save = async (event: React.FormEvent) => {
    event.preventDefault();
    const name = fields.title.trim();
    if (!name || saving) return;
    setError("");
    setSaving(true);
    try {
      const localized: Record<string, string> = {};
      if (fields.russian.trim()) localized.ru = fields.russian.trim();
      if (fields.english.trim()) localized.en = fields.english.trim();
      const created = await createTeamTitle(slug, {
        title: name,
        localized_titles: localized,
        alt_titles: fields.altTitles.split("\n").map((line) => line.trim()).filter(Boolean),
        description: fields.description.trim(),
        type: fields.type,
        status: fields.status,
        year: fields.year.trim() ? Number(fields.year.trim()) : null,
        genres: fields.genres,
        is_adult: fields.isAdult,
        source: fields.source,
        source_id: fields.sourceId,
        cover_url: fields.coverUrl,
      });
      onCreated(created);
    } catch (createError) {
      setError(titleCreateErrorMessage(createError));
    } finally {
      setSaving(false);
    }
  };

  const problem = error && (
    <p className={styles.errorBox} role="alert">
      <AlertTriangle aria-hidden="true" />
      <span>{error}</span>
    </p>
  );

  if (step === "search") {
    return (
      <section className={styles.uploadPanel} aria-label="Новый тайтл">
        <form className={styles.formGrid} onSubmit={search}>
          <div className={`${styles.field} ${styles.fullRow}`}>
            Название в справочнике
            <div className={styles.lookupRow}>
              <input
                ref={searchInput}
                className="input"
                value={query}
                onChange={(event) => setQuery(event.target.value)}
                placeholder="Например, Ookiku Furikabutte"
              />
              <button type="submit" className={styles.ghostButton} disabled={query.trim().length < 2 || searching}>
                <Search className="h-4 w-4" aria-hidden="true" />
                {searching ? "Ищем…" : "Найти"}
              </button>
            </div>
            <span className={styles.hint}>
              Ищем описание, год, жанры и обложку в открытом справочнике — глав оттуда не берём.
              Всё, что найдётся, вы сможете исправить на следующем шаге.
            </span>
          </div>
        </form>

        {problem}

        {candidates !== null && (
          candidates.length ? (
            <ul className={styles.candidateList}>
              {candidates.map((candidate) => (
                <li key={candidate.source_id}>
                  <button
                    type="button"
                    className={styles.candidate}
                    onClick={() => choose(candidate)}
                    disabled={loadingId !== null}
                  >
                    {candidate.cover_url
                      ? <img src={candidate.cover_url} alt="" loading="lazy" />
                      : <span className={styles.candidateFallback} aria-hidden="true" />}
                    <span className={styles.candidateBody}>
                      <strong>{candidate.name || candidate.original_name}</strong>
                      <span>
                        {[candidate.original_name !== candidate.name ? candidate.original_name : "", candidate.year]
                          .filter(Boolean)
                          .join(" · ")}
                      </span>
                    </span>
                    {loadingId === candidate.source_id && <span className={styles.candidateBusy}>Открываем…</span>}
                  </button>
                </li>
              ))}
            </ul>
          ) : (
            <p className={styles.message}>Справочник ничего не нашёл по этому названию.</p>
          )
        )}

        <div className={styles.actionsRow}>
          <button type="button" className={styles.ghostButton} onClick={byHand}>Заполнить вручную</button>
          <button type="button" className={styles.linkButton} onClick={onCancel}>Отмена</button>
        </div>
      </section>
    );
  }

  return (
    <form className={styles.uploadPanel} onSubmit={save} aria-label="Новый тайтл">
      <button type="button" className={styles.backStep} onClick={() => setStep("search")}>
        <ArrowLeft className="h-4 w-4" aria-hidden="true" />Назад к поиску
      </button>

      <div className={styles.formGrid}>
        {fields.coverUrl && (
          <div className={`${styles.field} ${styles.fullRow}`}>
            Обложка
            <div className={styles.chosenTitle}>
              <img src={fields.coverUrl} alt="" />
              <span className={styles.chosenTitleBody}>
                <strong>Скопируем к себе</strong>
                <span>Обложку можно будет заменить на странице тайтла</span>
              </span>
              <button
                type="button"
                className={styles.iconButton}
                style={{ marginLeft: "auto" }}
                aria-label="Не брать обложку"
                onClick={() => set("coverUrl", null)}
              >
                <X aria-hidden="true" />
              </button>
            </div>
          </div>
        )}

        <label className={`${styles.field} ${styles.fullRow}`}>
          Название на сайте
          <input
            className="input"
            value={fields.title}
            onChange={(event) => set("title", event.target.value)}
            maxLength={300}
            required
          />
        </label>

        <label className={styles.field}>
          Русское название
          <input className="input" value={fields.russian} onChange={(event) => set("russian", event.target.value)} />
        </label>

        <label className={styles.field}>
          Английское название
          <input className="input" value={fields.english} onChange={(event) => set("english", event.target.value)} />
        </label>

        <label className={`${styles.field} ${styles.fullRow}`}>
          Другие названия
          <textarea
            className="input"
            rows={3}
            value={fields.altTitles}
            onChange={(event) => set("altTitles", event.target.value)}
          />
          <span className={styles.hint}>По одному в строке — по ним тайтл тоже будет находиться поиском.</span>
        </label>

        <label className={`${styles.field} ${styles.fullRow}`}>
          Описание
          <textarea
            className="input"
            rows={7}
            maxLength={8000}
            value={fields.description}
            onChange={(event) => set("description", event.target.value)}
          />
        </label>

        <label className={styles.field}>
          Тип
          <select className="input" value={fields.type} onChange={(event) => set("type", event.target.value)}>
            {TYPES.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
        </label>

        <label className={styles.field}>
          Статус
          <select className="input" value={fields.status} onChange={(event) => set("status", event.target.value)}>
            {STATUSES.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
          </select>
        </label>

        <label className={styles.field}>
          Год
          <input
            className={`input ${styles.narrow}`}
            inputMode="numeric"
            placeholder="2003"
            value={fields.year}
            onChange={(event) => set("year", event.target.value.replace(/\D/g, "").slice(0, 4))}
          />
        </label>

        <label className={`${styles.field} ${styles.checkboxField}`}>
          <input
            type="checkbox"
            checked={fields.isAdult}
            onChange={(event) => set("isAdult", event.target.checked)}
          />
          <span>18+</span>
        </label>

        <div className={`${styles.field} ${styles.fullRow}`}>
          Жанры
          {fields.genres.length ? (
            <div className={styles.chipCell}>
              {fields.genres.map((genre) => (
                <span key={genre} className={styles.chip}>
                  {genre}
                  <button
                    type="button"
                    className={styles.chipRemove}
                    aria-label={`Убрать жанр ${genre}`}
                    onClick={() => set("genres", fields.genres.filter((other) => other !== genre))}
                  >
                    <X aria-hidden="true" />
                  </button>
                </span>
              ))}
            </div>
          ) : (
            <span className={styles.hint}>Ни одного — тайтл не попадёт в подборки по жанрам.</span>
          )}
          <span className={styles.hint}>
            Жанры сопоставляются с нашим справочником по английским названиям, поэтому их нельзя переписать —
            только убрать лишнее.
          </span>
        </div>
      </div>

      {problem}

      <div className={styles.actionsRow}>
        <button type="submit" className={`btn btn-primary ${styles.submitButton}`} disabled={!fields.title.trim() || saving}>
          <BookPlus className="h-4 w-4" aria-hidden="true" />
          {saving ? "Заводим…" : "Завести тайтл"}
        </button>
        <button type="button" className={styles.linkButton} onClick={onCancel}>Отмена</button>
      </div>
    </form>
  );
}
