"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import { BookOpen, GripVertical, Languages, Pencil, Trash2 } from "lucide-react";
import { deleteTeamRelease, fetchTeamReleases, fetchTeamTitles } from "@/lib/api";
import { chapterLanguageLabel } from "@/lib/chapter-language";
import { getLocalizedTitle, useTitleLanguage } from "@/lib/title-language";
import type { TeamRelease, Title } from "@/types/types";
import { TeamUploadsConfirmDialog } from "@/components/team-uploads-confirm-dialog";
import { TeamTitleNamesDialog } from "@/components/team-title-names-dialog";
import { TeamUploadsEditDialog } from "@/components/team-uploads-edit-dialog";
import { UPLOAD_LANGUAGES, plural, saveErrorMessage } from "@/components/team-uploads-strings";
import styles from "../app/team/[slug]/uploads/team-uploads.module.css";

interface ReleaseGroup { titleId: number; titleName: string; cover: string | null; releases: TeamRelease[] }

function byChapterDesc(left: TeamRelease, right: TeamRelease): number {
  const difference = Number(right.chapter_number) - Number(left.chapter_number);
  if (Number.isFinite(difference) && difference !== 0) return difference;
  return right.chapter_number.localeCompare(left.chapter_number, "ru", { numeric: true });
}

function formatDate(value: string): string {
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? "—"
    : date.toLocaleDateString("ru-RU", { day: "2-digit", month: "2-digit", year: "2-digit" });
}

export function TeamUploadsList({ slug, reloadToken }: { slug: string; reloadToken: number }) {
  const router = useRouter();
  const titleLanguage = useTitleLanguage((state) => state.language);

  const [releases, setReleases] = useState<TeamRelease[]>([]);
  const [total, setTotal] = useState(0);
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(true);
  const [loadError, setLoadError] = useState("");
  const [teamTitles, setTeamTitles] = useState<Title[]>([]);

  const [titleFilter, setTitleFilter] = useState("");
  const [languageFilter, setLanguageFilter] = useState("");
  const [numberFilter, setNumberFilter] = useState("");

  const [naming, setNaming] = useState<Title | null>(null);
  const [editing, setEditing] = useState<TeamRelease | null>(null);
  const [deleting, setDeleting] = useState<TeamRelease | null>(null);
  const [deleteBusy, setDeleteBusy] = useState(false);
  const [deleteError, setDeleteError] = useState("");
  const [announcement, setAnnouncement] = useState("");

  const editButtons = useRef(new Map<number, HTMLButtonElement>());
  const groupHeaders = useRef(new Map<number, HTMLDivElement>());

  const load = useCallback(async (nextPage: number, replace: boolean) => {
    setLoading(true);
    setLoadError("");
    try {
      const response = await fetchTeamReleases(slug, {
        page: nextPage,
        ...(titleFilter ? { title_id: Number(titleFilter) } : {}),
      });
      setTotal(response.total);
      setReleases((current) => (replace ? response.items : [...current, ...response.items]));
      setPage(nextPage);
    } catch {
      setLoadError("Не удалось загрузить список релизов.");
    } finally {
      setLoading(false);
    }
  }, [slug, titleFilter]);

  useEffect(() => { void load(1, true); }, [load, reloadToken]);

  useEffect(() => {
    fetchTeamTitles(slug, 1, 100).then((response) => setTeamTitles(response.items)).catch(() => setTeamTitles([]));
  }, [slug, reloadToken]);

  // The release rows carry `title.title` -- the name the catalogue was seeded
  // with, romaji for a good half of them. The team's own titles are already
  // fetched for the filter above, and they carry every name the title has, so
  // the header can show the one the reader would see and the dialog can know
  // which languages are still missing.
  const titlesById = useMemo(
    () => new Map(teamTitles.map((title) => [title.id, title])),
    [teamTitles],
  );

  // Only `title_id` is a server filter; language and chapter number narrow what
  // has already been fetched, which is what the "Показать ещё" pattern allows.
  const visible = useMemo(() => releases.filter((release) => (
    (!languageFilter || release.language === languageFilter)
    && (!numberFilter.trim() || release.chapter_number.startsWith(numberFilter.trim()))
  )), [languageFilter, numberFilter, releases]);

  const groups = useMemo(() => {
    const map = new Map<number, ReleaseGroup>();
    for (const release of visible) {
      const group = map.get(release.title_id)
        ?? { titleId: release.title_id, titleName: release.title_name, cover: release.title_cover, releases: [] };
      group.releases.push(release);
      map.set(release.title_id, group);
    }
    return [...map.values()].map((group) => ({ ...group, releases: [...group.releases].sort(byChapterDesc) }));
  }, [visible]);

  const confirmDelete = async () => {
    if (!deleting) return;
    setDeleteBusy(true);
    setDeleteError("");
    const removed = deleting;
    try {
      await deleteTeamRelease(slug, removed.release_id);
      const group = groups.find((item) => item.titleId === removed.title_id);
      const index = group?.releases.findIndex((item) => item.release_id === removed.release_id) ?? -1;
      const next = group?.releases[index + 1] ?? group?.releases[index - 1] ?? null;

      setReleases((current) => current.filter((item) => item.release_id !== removed.release_id));
      setTotal((current) => Math.max(0, current - 1));
      setDeleting(null);
      setAnnouncement(`Глава ${removed.chapter_number} удалена`);
      // The trigger vanishes with its row, so focus has to be placed by hand.
      window.setTimeout(() => {
        const target = next ? editButtons.current.get(next.release_id) : groupHeaders.current.get(removed.title_id);
        target?.focus();
      }, 0);
    } catch (error) {
      setDeleteError(saveErrorMessage(error));
    } finally {
      setDeleteBusy(false);
    }
  };

  return (
    <section>
      <div className={styles.filters}>
        <label className="sr-only" htmlFor="team-uploads-title-filter">Тайтл</label>
        <select
          id="team-uploads-title-filter"
          className="input"
          value={titleFilter}
          onChange={(event) => setTitleFilter(event.target.value)}
        >
          <option value="">Все тайтлы</option>
          {teamTitles.map((title) => (
            <option key={title.id} value={title.id}>{getLocalizedTitle(title, titleLanguage)}</option>
          ))}
        </select>

        <label className="sr-only" htmlFor="team-uploads-language-filter">Язык</label>
        <select
          id="team-uploads-language-filter"
          className="input"
          value={languageFilter}
          onChange={(event) => setLanguageFilter(event.target.value)}
        >
          <option value="">Все языки</option>
          {UPLOAD_LANGUAGES.map((code) => <option key={code} value={code}>{chapterLanguageLabel(code)}</option>)}
        </select>

        <label className="sr-only" htmlFor="team-uploads-number-filter">Номер главы</label>
        <input
          id="team-uploads-number-filter"
          className={`input ${styles.filterNumber}`}
          placeholder="Номер главы"
          inputMode="decimal"
          value={numberFilter}
          onChange={(event) => setNumberFilter(event.target.value)}
        />
      </div>

      <p className={styles.liveRegion} aria-live="polite">{announcement}</p>

      {loadError && (
        <p className={styles.alertRow} role="alert">
          {loadError}
          <button type="button" className={styles.ghostButton} onClick={() => void load(1, true)}>Повторить</button>
        </p>
      )}

      {!loading && !groups.length && !loadError && (
        <div className={styles.emptyPanel}>
          <BookOpen aria-hidden="true" />
          <h3>Ещё ни одной главы</h3>
          <p>Загрузите архив выше — глава появится в читалке сразу.</p>
        </div>
      )}

      {groups.map((group) => (
        <div key={group.titleId}>
          <div
            className={styles.groupHeader}
            tabIndex={-1}
            ref={(node) => { if (node) groupHeaders.current.set(group.titleId, node); }}
          >
            {group.cover
              ? <img src={group.cover} alt="" />
              : <span className={styles.groupCoverFallback} aria-hidden="true" />}
            <h3 className={styles.groupName}>
              {(() => {
                const known = titlesById.get(group.titleId);
                return known ? getLocalizedTitle(known, titleLanguage) : group.titleName;
              })()}
            </h3>
            <span className={styles.groupCount}>
              {group.releases.length} {plural(group.releases.length, "глава", "главы", "глав")}
            </span>
            {titlesById.has(group.titleId) && (
              <button
                type="button"
                className={styles.groupAction}
                aria-label="Название тайтла"
                onClick={() => setNaming(titlesById.get(group.titleId) ?? null)}
              >
                <Languages aria-hidden="true" />
                <span>Название</span>
              </button>
            )}
          </div>

          {group.releases.map((release) => (
            <div className={styles.releaseRow} key={release.release_id}>
              <div className={styles.rowMain}>
                <div className={`${styles.chapterCell} ${release.is_available ? "" : styles.hiddenChapter}`}>
                  {release.chapter_number}
                  {release.volume_number && <small>т. {release.volume_number}</small>}
                </div>
                <div className={styles.nameCell}>
                  {release.name || <span className={styles.emptyName}>—</span>}
                </div>
                <div className={styles.chipCell}>
                  <span className={styles.chip}>{chapterLanguageLabel(release.language)}</span>
                  {!release.is_available && <span className={`${styles.chip} ${styles.chipMuted}`}>скрыта</span>}
                </div>
              </div>
              <div className={styles.rowMeta}>
                <div className={styles.numberCell}>{release.pages_count} стр.</div>
                <div className={styles.dateCell}>{formatDate(release.created_at)}</div>
              </div>
              <div className={styles.rowActions}>
                <button
                  type="button"
                  ref={(node) => { if (node) editButtons.current.set(release.release_id, node); }}
                  className={`${styles.iconButton} ${styles.labelledAction}`}
                  aria-label={`Редактировать главу ${release.chapter_number}`}
                  onClick={() => setEditing(release)}
                >
                  <Pencil aria-hidden="true" /><span className={styles.actionLabel}>Редактировать</span>
                </button>
                <button
                  type="button"
                  className={`${styles.iconButton} ${styles.labelledAction}`}
                  aria-label={`Порядок страниц главы ${release.chapter_number}`}
                  onClick={() => router.push(`/team/${slug}/uploads/${release.release_id}/pages?title_id=${release.title_id}`)}
                >
                  <GripVertical aria-hidden="true" /><span className={styles.actionLabel}>Порядок страниц</span>
                </button>
                <span className={styles.actionSeparator} aria-hidden="true" />
                <button
                  type="button"
                  className={`${styles.iconButton} ${styles.dangerButton}`}
                  aria-label={`Удалить главу ${release.chapter_number}`}
                  onClick={() => { setDeleteError(""); setDeleting(release); }}
                >
                  <Trash2 aria-hidden="true" />
                </button>
              </div>
            </div>
          ))}
        </div>
      ))}

      {releases.length < total && (
        <button
          type="button"
          className={`btn btn-secondary ${styles.moreButton}`}
          disabled={loading}
          onClick={() => void load(page + 1, false)}
        >
          {loading ? "Загружаем…" : "Показать ещё"}
        </button>
      )}

      <TeamTitleNamesDialog
        slug={slug}
        title={naming}
        onOpenChange={(open) => { if (!open) setNaming(null); }}
        onSaved={(saved) => {
          setTeamTitles((current) => current.map((item) => (item.id === saved.id ? saved : item)));
          setAnnouncement(`Название сохранено: ${getLocalizedTitle(saved, titleLanguage)}`);
        }}
      />

      <TeamUploadsEditDialog
        slug={slug}
        release={editing}
        onOpenChange={(open) => { if (!open) setEditing(null); }}
        onSaved={(saved) => setReleases((current) => current.map((item) => (
          item.release_id === saved.release_id ? saved : item
        )))}
      />

      <TeamUploadsConfirmDialog
        open={!!deleting}
        onOpenChange={(open) => { if (!open) setDeleting(null); }}
        title={`Удалить главу ${deleting?.chapter_number ?? ""}?`}
        description={`Будут удалены ${deleting?.pages_count ?? 0} ${plural(deleting?.pages_count ?? 0, "страница", "страницы", "страниц")} и сами файлы из хранилища. У читателей, открывших главу, она перестанет работать. Отменить это нельзя.`}
        confirmLabel="Удалить главу"
        typedConfirmation={{ value: deleting?.chapter_number ?? "", label: "Введите номер главы, чтобы подтвердить" }}
        busy={deleteBusy}
        error={deleteError}
        onConfirm={() => void confirmDelete()}
      />
    </section>
  );
}
