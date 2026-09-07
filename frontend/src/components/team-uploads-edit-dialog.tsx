"use client";

import { useEffect, useState } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { X } from "lucide-react";
import { updateTeamRelease } from "@/lib/api";
import { chapterLanguageLabel } from "@/lib/chapter-language";
import type { TeamRelease } from "@/types/types";
import { UPLOAD_LANGUAGES, saveErrorMessage } from "@/components/team-uploads-strings";
import styles from "../app/team/[slug]/uploads/team-uploads.module.css";

interface EditDialogProps {
  slug: string;
  release: TeamRelease | null;
  onOpenChange: (open: boolean) => void;
  onSaved: (release: TeamRelease) => void;
}

export function TeamUploadsEditDialog({ slug, release, onOpenChange, onSaved }: EditDialogProps) {
  const [name, setName] = useState("");
  const [chapterNumber, setChapterNumber] = useState("");
  const [volumeNumber, setVolumeNumber] = useState("");
  const [language, setLanguage] = useState("ru");
  const [available, setAvailable] = useState(true);
  const [saving, setSaving] = useState(false);
  const [error, setError] = useState("");

  useEffect(() => {
    if (!release) return;
    setName(release.name ?? "");
    setChapterNumber(release.chapter_number);
    setVolumeNumber(release.volume_number ?? "");
    setLanguage(release.language);
    setAvailable(release.is_available);
    setError("");
  }, [release]);

  const numberChanged = !!release && chapterNumber.trim() !== release.chapter_number;

  const save = async () => {
    if (!release) return;
    setSaving(true);
    setError("");
    try {
      const saved = await updateTeamRelease(slug, release.release_id, {
        name: name.trim() || null,
        chapter_number: chapterNumber.trim(),
        volume_number: volumeNumber.trim() || null,
        language,
        is_available: available,
      });
      onSaved(saved);
      onOpenChange(false);
    } catch (saveError) {
      setError(saveErrorMessage(saveError));
    } finally {
      setSaving(false);
    }
  };

  return (
    <Dialog.Root open={!!release} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-[90] bg-black/70 backdrop-blur-[2px]" />
        <Dialog.Content className="fixed left-1/2 top-1/2 z-[100] w-[calc(100%-2rem)] max-w-lg -translate-x-1/2 -translate-y-1/2 border border-border bg-card p-6 shadow-2xl focus:outline-none sm:p-8">
          <Dialog.Close className="absolute right-4 top-4 p-1 text-muted-foreground transition-colors hover:text-foreground" aria-label="Закрыть">
            <X className="h-5 w-5" />
          </Dialog.Close>
          <Dialog.Title className="pr-8 text-2xl font-semibold">
            Глава {release?.chapter_number} · {release?.title_name}
          </Dialog.Title>
          <Dialog.Description className="sr-only">Правка данных релиза команды.</Dialog.Description>

          <div className={styles.dialogFields}>
            <label className={styles.field}>
              Название главы
              <input className="input" placeholder="Необязательно" value={name} onChange={(event) => setName(event.target.value)} />
            </label>
            <label className={styles.field}>
              Номер главы
              <input className="input" inputMode="decimal" value={chapterNumber} onChange={(event) => setChapterNumber(event.target.value)} />
              {numberChanged && (
                <span className={styles.hint}>
                  Глава переедет к другому номеру тайтла. Прогресс чтения читателей считается по номеру.
                </span>
              )}
            </label>
            <label className={styles.field}>
              Том
              <input className="input" inputMode="numeric" value={volumeNumber} onChange={(event) => setVolumeNumber(event.target.value)} />
            </label>
            <label className={styles.field}>
              Язык
              <select className="input" value={language} onChange={(event) => setLanguage(event.target.value)}>
                {UPLOAD_LANGUAGES.map((code) => <option key={code} value={code}>{chapterLanguageLabel(code)}</option>)}
              </select>
            </label>
            <label className={styles.switchRow}>
              <input type="checkbox" checked={available} onChange={(event) => setAvailable(event.target.checked)} />
              Доступна читателям
            </label>
          </div>

          {error && <p role="alert" className={styles.saveError} style={{ marginTop: 16 }}>{error}</p>}

          <div className={styles.dialogFooter}>
            <button type="button" className="btn btn-secondary" onClick={() => onOpenChange(false)}>Отмена</button>
            <button type="button" className="btn btn-primary" disabled={saving || !chapterNumber.trim()} onClick={save}>
              {saving ? "Сохраняем…" : "Сохранить"}
            </button>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
