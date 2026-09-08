"use client";

import { useRef, useState } from "react";
import Link from "next/link";
import { AlertTriangle, Check, FileArchive, Upload, UploadCloud, X } from "lucide-react";
import { uploadTeamChapter } from "@/lib/api";
import { chapterLanguageLabel } from "@/lib/chapter-language";
import { getLocalizedTitle, useTitleLanguage } from "@/lib/title-language";
import type { Title } from "@/types/types";
import { SearchAutocomplete } from "@/components/search-autocomplete";
import { TeamTitleCreate } from "@/components/team-title-create";
import { MAX_ARCHIVE_BYTES, UPLOAD_LANGUAGES, formatBytes, plural, uploadErrorMessage } from "@/components/team-uploads-strings";
import styles from "../app/team/[slug]/uploads/team-uploads.module.css";

interface UploadResult { releaseId: number; pagesCount: number; chapterNumber: string; titleId: number }

const ARCHIVE_EXTENSIONS = [".zip", ".cbz"];

function looksLikeArchive(file: File): boolean {
  return ARCHIVE_EXTENSIONS.some((extension) => file.name.toLowerCase().endsWith(extension));
}

/** Announce only at the quarters; every tick would turn a reader into noise. */
function announcedStep(percent: number): number {
  return Math.floor(percent / 25) * 25;
}

export function TeamUploadsForm({
  slug,
  verified,
  onUploaded,
}: {
  slug: string;
  /** Only a verified team may bring in a title nobody has reviewed. */
  verified: boolean;
  onUploaded: () => void;
}) {
  const titleLanguage = useTitleLanguage((state) => state.language);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const [title, setTitle] = useState<Title | null>(null);
  const [query, setQuery] = useState("");
  const [file, setFile] = useState<File | null>(null);
  const [dragging, setDragging] = useState(false);
  const [chapterNumber, setChapterNumber] = useState("");
  const [language, setLanguage] = useState("ru");
  const [name, setName] = useState("");
  const [creating, setCreating] = useState(false);

  const [phase, setPhase] = useState<"idle" | "sending" | "unpacking">("idle");
  const [percent, setPercent] = useState(0);
  const [error, setError] = useState("");
  const [result, setResult] = useState<UploadResult | null>(null);

  const busy = phase !== "idle";
  const ready = !!title && !!file && chapterNumber.trim() !== "" && language !== "";
  const sentBytes = file ? Math.round((file.size * percent) / 100) : 0;

  const pickFile = (candidate: File | null) => {
    if (!candidate) return;
    setResult(null);
    if (!looksLikeArchive(candidate)) {
      setError("Не удалось прочитать архив. Нужен обычный .zip или .cbz без пароля.");
      return;
    }
    if (candidate.size > MAX_ARCHIVE_BYTES) {
      setError("Архив больше 200 МБ. Разделите его или пережмите страницы.");
      return;
    }
    setError("");
    setFile(candidate);
  };

  const reset = () => {
    setTitle(null);
    setQuery("");
    setCreating(false);
    setFile(null);
    setChapterNumber("");
    setName("");
    setError("");
    setResult(null);
    if (fileInputRef.current) fileInputRef.current.value = "";
  };

  /** Teams post one title's chapters in a row: keep the title and the language. */
  const uploadAnother = () => {
    const previous = result?.chapterNumber ?? "";
    const asInteger = Number(previous);
    setResult(null);
    setFile(null);
    setName("");
    setChapterNumber(Number.isInteger(asInteger) && previous.trim() !== "" ? String(asInteger + 1) : "");
    if (fileInputRef.current) fileInputRef.current.value = "";
  };

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!title || !file || !ready) return;
    setError("");
    setResult(null);
    setPercent(0);
    setPhase("sending");
    try {
      const response = await uploadTeamChapter(
        slug,
        {
          file,
          title_id: title.id,
          chapter_number: chapterNumber.trim(),
          name: name.trim() || undefined,
          language,
        },
        (value) => {
          setPercent(value);
          if (value >= 100) setPhase("unpacking");
        },
      );
      setResult({
        releaseId: response.release_id,
        pagesCount: response.pages_count,
        chapterNumber: chapterNumber.trim(),
        titleId: title.id,
      });
      onUploaded();
    } catch (uploadError) {
      setError(uploadErrorMessage(uploadError, chapterNumber.trim()));
    } finally {
      setPhase("idle");
      setPercent(0);
    }
  };

  if (creating) {
    return (
      <TeamTitleCreate
        slug={slug}
        initialQuery={query}
        onCreated={(created) => { setCreating(false); setQuery(""); setTitle(created); }}
        onCancel={() => setCreating(false)}
      />
    );
  }

  if (result) {
    return (
      <section className={styles.uploadPanel} aria-label="Результат загрузки">
        <div className={styles.successBox} role="status">
          <Check aria-hidden="true" />
          <span>
            Глава {result.chapterNumber} загружена — {result.pagesCount}{" "}
            {plural(result.pagesCount, "страница", "страницы", "страниц")}
          </span>
          <Link href={`/title/${result.titleId}`}>Открыть тайтл</Link>
          <Link href={`/team/${slug}/uploads/${result.releaseId}/pages?title_id=${result.titleId}`}>Порядок страниц</Link>
          <button type="button" className={styles.linkButton} onClick={uploadAnother}>Загрузить ещё</button>
        </div>
      </section>
    );
  }

  return (
    <form className={styles.uploadPanel} onSubmit={submit}>
      <div className={styles.formGrid}>
        <div className={`${styles.field} ${styles.fullRow}`}>
          Тайтл
          {title ? (
            <div className={styles.chosenTitle}>
              {title.cover_image
                ? <img src={title.cover_image} alt="" />
                : <span className={styles.chosenTitleFallback} aria-hidden="true" />}
              <span className={styles.chosenTitleBody}>
                <strong>{getLocalizedTitle(title, titleLanguage)}</strong>
                <span>#{title.id}</span>
              </span>
              <button
                type="button"
                className={styles.iconButton}
                style={{ marginLeft: "auto" }}
                aria-label="Выбрать другой тайтл"
                onClick={() => { setTitle(null); setQuery(""); }}
              >
                <X aria-hidden="true" />
              </button>
            </div>
          ) : (
            <SearchAutocomplete
              value={query}
              onChange={setQuery}
              onSubmit={() => undefined}
              onSelect={(selected) => { setTitle(selected); setQuery(""); }}
              inputClassName="input w-full pl-9 pr-3 py-2"
              placeholder="Найдите тайтл по названию"
            />
          )}
          {!title && (verified ? (
            <span className={styles.hint}>
              Нет нужного тайтла?{" "}
              <button type="button" className={styles.linkButton} onClick={() => setCreating(true)}>
                Завести новый
              </button>
            </span>
          ) : (
            <span className={styles.hint}>
              Если тайтла нет на сайте, завести его могут только проверенные команды.
              Напишите администратору.
            </span>
          ))}
        </div>

        <div className={`${styles.field} ${styles.fullRow}`}>
          Файл главы
          {file ? (
            <div className={styles.fileRow}>
              <FileArchive aria-hidden="true" />
              <span className={styles.fileName}>{file.name}</span>
              <span className={styles.fileSize}>{formatBytes(file.size)}</span>
              <button
                type="button"
                className={styles.ghostButton}
                style={{ marginLeft: "auto" }}
                onClick={() => { setFile(null); if (fileInputRef.current) fileInputRef.current.value = ""; }}
              >
                Убрать
              </button>
            </div>
          ) : (
            <div
              className={`${styles.dropzone} ${dragging ? styles.dropzoneOver : ""}`}
              onDragOver={(event) => { event.preventDefault(); setDragging(true); }}
              onDragLeave={() => setDragging(false)}
              onDrop={(event) => {
                event.preventDefault();
                setDragging(false);
                pickFile(event.dataTransfer.files?.[0] ?? null);
              }}
            >
              <UploadCloud aria-hidden="true" />
              <span className={styles.dropzoneText}>Перетащите .zip или .cbz сюда</span>
              <label className={styles.dropzonePick}>
                или выберите файл
                <input
                  ref={fileInputRef}
                  className={styles.visuallyHidden}
                  type="file"
                  accept=".zip,.cbz,application/zip"
                  onChange={(event) => pickFile(event.target.files?.[0] ?? null)}
                />
              </label>
            </div>
          )}
          <span className={styles.hint}>
            До 200 МБ и 500 страниц. Порядок страниц — по именам файлов: <code>001.jpg</code>, <code>002.jpg</code>.
            Файлы <code>1.jpg</code> и <code>10.jpg</code> встанут правильно, но нумерацию с нулями проверить проще.
          </span>
        </div>

        <label className={styles.field}>
          Глава
          <input
            className={`input ${styles.narrow}`}
            inputMode="decimal"
            placeholder="12.5"
            value={chapterNumber}
            onChange={(event) => setChapterNumber(event.target.value)}
            required
          />
        </label>

        <label className={styles.field}>
          Язык
          <select className="input" value={language} onChange={(event) => setLanguage(event.target.value)}>
            {UPLOAD_LANGUAGES.map((code) => (
              <option key={code} value={code}>{chapterLanguageLabel(code)}</option>
            ))}
          </select>
        </label>

        <label className={`${styles.field} ${styles.fullRow}`}>
          Название главы
          <input
            className="input"
            placeholder="Необязательно"
            value={name}
            onChange={(event) => setName(event.target.value)}
          />
        </label>
      </div>

      {error && (
        <p className={styles.errorBox} role="alert">
          <AlertTriangle aria-hidden="true" />
          <span>{error}</span>
        </p>
      )}

      {busy ? (
        <div className={styles.progressBlock}>
          <div className={styles.progressHead}>
            <span>
              {phase === "unpacking"
                ? "Распаковываем архив…"
                : `Отправлено ${formatBytes(sentBytes)} из ${formatBytes(file?.size ?? 0)} · ${percent} %`}
            </span>
          </div>
          <div
            className={styles.progressTrack}
            role="progressbar"
            aria-label="Загрузка архива"
            aria-valuemin={0}
            aria-valuemax={100}
            aria-valuenow={phase === "unpacking" ? undefined : percent}
          >
            {phase === "unpacking"
              ? <span className={styles.progressIndeterminate} />
              : <span className={styles.progressFill} style={{ width: `${percent}%` }} />}
          </div>
          <p className="sr-only" aria-live="polite">
            {phase === "unpacking" ? "Распаковываем архив" : `Отправлено ${announcedStep(percent)} процентов`}
          </p>
        </div>
      ) : (
        <div className={styles.actionsRow}>
          <button type="submit" className={`btn btn-primary ${styles.submitButton}`} disabled={!ready}>
            <Upload className="h-4 w-4" aria-hidden="true" />Загрузить главу
          </button>
          <button type="button" className={styles.ghostButton} onClick={reset}>Очистить форму</button>
        </div>
      )}
    </form>
  );
}
