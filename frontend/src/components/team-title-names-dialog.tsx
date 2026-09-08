"use client";

import { useEffect, useMemo, useState } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { X } from "lucide-react";
import { addTeamTitleNames } from "@/lib/api";
import type { Title } from "@/types/types";
import {
  NAME_LANGUAGE_LABELS,
  UPLOAD_LANGUAGES,
  titleNamesErrorMessage,
} from "@/components/team-uploads-strings";
import styles from "../app/team/[slug]/uploads/team-uploads.module.css";

interface NamesDialogProps {
  slug: string;
  title: Title | null;
  onOpenChange: (open: boolean) => void;
  onSaved: (title: Title) => void;
}

function named(title: Title | null, code: string): string {
  return (title?.localized_titles?.[code] ?? "").trim();
}

/**
 * The name a title is read and searched under, filled in by the team that
 * translates it.
 *
 * MangaDex carries a great many works under a romaji name and nothing else,
 * and such a title is invisible to anyone typing its Russian name -- which is
 * how everyone here searches. The team knows the name, so this is where it
 * gets written; the site displays it everywhere from the same field.
 *
 * Adding only. What the catalogue already says stands, and is shown here as
 * plain text: the row is shared by every reader and every other team, and one
 * team renaming a work for all of them is not a thing to make easy.
 */
export function TeamTitleNamesDialog({ slug, title, onOpenChange, onSaved }: NamesDialogProps) {
  const [language, setLanguage] = useState("ru");
  const [name, setName] = useState("");
  const [alternatives, setAlternatives] = useState("");
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  const missing = useMemo(
    () => UPLOAD_LANGUAGES.filter((code) => !named(title, code)),
    [title],
  );
  const present = useMemo(
    () => UPLOAD_LANGUAGES.filter((code) => named(title, code)),
    [title],
  );

  useEffect(() => {
    if (!title) return;
    setLanguage(missing[0] ?? "");
    setName("");
    setAlternatives("");
    setError("");
    // `missing` is derived from `title`, and re-running on it would reset the
    // picker under the hands of anyone who changed it.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [title]);

  const extra = alternatives.split("\n").map((line) => line.trim()).filter(Boolean);
  const nothingToAdd = !name.trim() && !extra.length;

  const save = async () => {
    if (!title || nothingToAdd) return;
    setSaving(true);
    setError("");
    try {
      const saved = await addTeamTitleNames(slug, title.id, {
        localized_titles: name.trim() && language ? { [language]: name.trim() } : {},
        alt_titles: extra,
      });
      onSaved(saved);
      onOpenChange(false);
    } catch (saveError) {
      setError(titleNamesErrorMessage(saveError));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog.Root open={!!title} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-[90] bg-black/70 backdrop-blur-[2px]" />
        <Dialog.Content className="fixed left-1/2 top-1/2 z-[100] w-[calc(100%-2rem)] max-w-lg -translate-x-1/2 -translate-y-1/2 border border-border bg-card p-6 shadow-2xl focus:outline-none sm:p-8">
          <Dialog.Close className="absolute right-4 top-4 p-1 text-muted-foreground transition-colors hover:text-foreground" aria-label="Закрыть">
            <X className="h-5 w-5" />
          </Dialog.Close>
          <Dialog.Title className="pr-8 text-2xl font-semibold">Название тайтла</Dialog.Title>
          <Dialog.Description className={styles.hint} style={{ marginTop: 8 }}>
            {title?.title}. Русское название — то, что читатели видят в каталоге и по чему ищут.
          </Dialog.Description>

          <div className={styles.dialogFields}>
            {!!present.length && (
              <div className={styles.field}>
                Уже в каталоге
                <dl className={styles.existingNames}>
                  {present.map((code) => (
                    <div key={code}>
                      <dt>{code}</dt>
                      <dd>{named(title, code)}</dd>
                    </div>
                  ))}
                </dl>
                <span className={styles.hint}>
                  Эти названия здесь не меняются — напишите администратору, если они неверны.
                </span>
              </div>
            )}

            {missing.length ? (
              <div className={styles.namesRow}>
                <label className={styles.field}>
                  Язык
                  <select className="input" value={language} onChange={(event) => setLanguage(event.target.value)}>
                    {missing.map((code) => (
                      <option key={code} value={code}>{NAME_LANGUAGE_LABELS[code] ?? code.toUpperCase()}</option>
                    ))}
                  </select>
                </label>
                <label className={styles.field}>
                  Название
                  <input
                    className="input"
                    value={name}
                    placeholder="Как тайтл называется на этом языке"
                    onChange={(event) => setName(event.target.value)}
                  />
                </label>
              </div>
            ) : (
              <p className={styles.hint}>У тайтла уже есть название на каждом языке сайта.</p>
            )}

            <label className={styles.field}>
              Другие названия
              <textarea
                className="input"
                rows={3}
                value={alternatives}
                placeholder="По одному в строке"
                onChange={(event) => setAlternatives(event.target.value)}
              />
              <span className={styles.hint}>
                Не показываются, но по ним тоже ищут: сокращения, второй перевод названия, оригинал латиницей.
              </span>
            </label>
          </div>

          {error && <p role="alert" className={styles.saveError} style={{ marginTop: 16 }}>{error}</p>}

          <div className={styles.dialogFooter}>
            <button type="button" className="btn btn-secondary" onClick={() => onOpenChange(false)}>Отмена</button>
            <button type="button" className="btn btn-primary" disabled={saving || nothingToAdd} onClick={save}>
              {saving ? "Сохраняем…" : "Сохранить"}
            </button>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
