"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { ArrowLeft, ArrowRight, ChevronLeft, Trash2 } from "lucide-react";
import { deleteTeamReleasePage, fetchTeamReleasePages, fetchTeamReleases, reorderTeamReleasePages } from "@/lib/api";
import type { TeamRelease, TeamReleasePage } from "@/types/types";
import { TeamUploadsConfirmDialog } from "@/components/team-uploads-confirm-dialog";
import { useTeamAccess } from "@/components/team-uploads-access";
import { plural, saveErrorMessage } from "@/components/team-uploads-strings";
import styles from "../app/team/[slug]/uploads/team-uploads.module.css";

const SCAN_PAGE_LIMIT = 20;

/**
 * There is no single-release endpoint, so the header's title and chapter come
 * from the team's own list. The `title_id` hint the list link carries makes
 * that one request instead of a walk through every page of releases.
 */
async function findRelease(slug: string, releaseId: number, titleId?: number): Promise<TeamRelease | null> {
  let seen = 0;
  for (let page = 1; page <= SCAN_PAGE_LIMIT; page += 1) {
    const response = await fetchTeamReleases(slug, { page, ...(titleId ? { title_id: titleId } : {}) });
    const found = response.items.find((item) => item.release_id === releaseId);
    if (found) return found;
    seen += response.items.length;
    if (!response.items.length || seen >= response.total) return null;
  }
  return null;
}

export function TeamUploadsPages({ slug, releaseId, titleId }: { slug: string; releaseId: number; titleId?: number }) {
  const access = useTeamAccess(slug, `/team/${slug}/uploads/${releaseId}/pages`);
  const router = useRouter();
  const [pages, setPages] = useState<TeamReleasePage[]>([]);
  const [original, setOriginal] = useState<TeamReleasePage[]>([]);
  const [release, setRelease] = useState<TeamRelease | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [saving, setSaving] = useState(false);
  const [announcement, setAnnouncement] = useState("");
  const [confirmingPage, setConfirmingPage] = useState<number | null>(null);
  const [leaving, setLeaving] = useState(false);
  const dragged = useRef<number | null>(null);

  const adopt = useCallback((items: TeamReleasePage[]) => {
    const ordered = [...items].sort((left, right) => left.position - right.position);
    setPages(ordered);
    setOriginal(ordered);
  }, []);

  // Both requests are member-only, so firing them before the gate answers would
  // show a 401 to somebody who is simply about to be sent to the login page.
  useEffect(() => {
    if (access.state !== "granted") return;
    setLoading(true);
    fetchTeamReleasePages(slug, releaseId)
      .then(adopt)
      .catch((loadError) => setError(saveErrorMessage(loadError)))
      .finally(() => setLoading(false));
  }, [access.state, adopt, releaseId, slug]);

  useEffect(() => {
    if (access.state !== "granted") return;
    void findRelease(slug, releaseId, titleId).then(setRelease).catch(() => setRelease(null));
  }, [access.state, releaseId, slug, titleId]);

  const changes = useMemo(
    () => pages.reduce((count, page, index) => count + (original[index]?.id === page.id ? 0 : 1), 0),
    [original, pages],
  );
  const dirty = changes > 0;

  useEffect(() => {
    if (!dirty) return undefined;
    const warn = (event: BeforeUnloadEvent) => { event.preventDefault(); event.returnValue = ""; };
    window.addEventListener("beforeunload", warn);
    return () => window.removeEventListener("beforeunload", warn);
  }, [dirty]);

  if (access.state === "checking") {
    return <main className={styles.page}><p className={styles.message}>Проверяем доступ…</p></main>;
  }
  if (access.state === "denied") return null;

  const move = (index: number, delta: number) => {
    const target = index + delta;
    if (target < 0 || target >= pages.length) return;
    setPages((current) => {
      const next = [...current];
      [next[index], next[target]] = [next[target], next[index]];
      return next;
    });
    setAnnouncement(`Страница переставлена на позицию ${target + 1}`);
  };

  const drop = (index: number) => {
    const from = dragged.current;
    dragged.current = null;
    if (from === null || from === index) return;
    setPages((current) => {
      const next = [...current];
      const [moved] = next.splice(from, 1);
      next.splice(index, 0, moved);
      return next;
    });
  };

  const save = async () => {
    setSaving(true);
    setError("");
    try {
      adopt(await reorderTeamReleasePages(slug, releaseId, pages.map((page) => page.id)));
      setAnnouncement("Порядок сохранён");
    } catch (saveError) {
      setError(saveErrorMessage(saveError));
    } finally {
      setSaving(false);
    }
  };

  const removePage = async (pageId: number, position: number) => {
    setConfirmingPage(null);
    try {
      await deleteTeamReleasePage(slug, releaseId, pageId);
      setPages((current) => current.filter((page) => page.id !== pageId));
      setOriginal((current) => current.filter((page) => page.id !== pageId));
      setAnnouncement(`Страница ${position} удалена`);
    } catch (deleteError) {
      setError(saveErrorMessage(deleteError));
    }
  };

  const backHref = `/team/${slug}/uploads`;
  const goBack = () => { if (dirty) setLeaving(true); else router.push(backHref); };

  return (
    <main className={styles.page}>
      <header className={styles.heading}>
        <div>
          {dirty ? (
            <button type="button" className={styles.backLink} onClick={goBack}>
              <ChevronLeft className="h-4 w-4" aria-hidden="true" />К релизам
            </button>
          ) : (
            <Link className={styles.backLink} href={backHref}>
              <ChevronLeft className="h-4 w-4" aria-hidden="true" />К релизам
            </Link>
          )}
          <h1>Порядок страниц</h1>
          <p>
            {release
              ? `${release.title_name} · глава ${release.chapter_number} · ${pages.length} ${plural(pages.length, "страница", "страницы", "страниц")}`
              : `${pages.length} ${plural(pages.length, "страница", "страницы", "страниц")}`}
          </p>
        </div>
      </header>

      <p className={styles.liveRegion} aria-live="polite">{announcement}</p>
      {error && <p className={styles.alertRow} role="alert">{error}</p>}
      {loading && <p className={styles.message}>Загружаем страницы…</p>}

      <ul className={styles.pagesGrid}>
        {pages.map((page, index) => (
          <li
            className={`${styles.pageCell} ${dragged.current === index ? styles.dragging : ""}`}
            key={page.id}
            draggable
            onDragStart={() => { dragged.current = index; }}
            onDragOver={(event) => event.preventDefault()}
            onDrop={(event) => { event.preventDefault(); drop(index); }}
          >
            <img src={page.url} alt={`Страница ${index + 1}`} loading="lazy" />
            <span className={styles.pageBadge}>{index + 1}</span>

            {confirmingPage === page.id ? (
              <div className={styles.cellConfirm}>
                <p>Удалить страницу {index + 1}?</p>
                <div>
                  <button type="button" className={styles.cellConfirmYes} onClick={() => void removePage(page.id, index + 1)}>Да</button>
                  <button type="button" autoFocus onClick={() => setConfirmingPage(null)}>Отмена</button>
                </div>
              </div>
            ) : (
              <div className={styles.cellActions}>
                <button type="button" aria-label={`Сдвинуть страницу ${index + 1} влево`} disabled={index === 0} onClick={() => move(index, -1)}>
                  <ArrowLeft aria-hidden="true" />
                </button>
                <button type="button" aria-label={`Сдвинуть страницу ${index + 1} вправо`} disabled={index === pages.length - 1} onClick={() => move(index, 1)}>
                  <ArrowRight aria-hidden="true" />
                </button>
                <button type="button" className={styles.cellDanger} aria-label={`Удалить страницу ${index + 1}`} onClick={() => setConfirmingPage(page.id)}>
                  <Trash2 aria-hidden="true" />
                </button>
              </div>
            )}
          </li>
        ))}
      </ul>

      <div className={styles.stickyBar}>
        <span className={styles.stickyCount}>
          {dirty ? `${changes} ${plural(changes, "изменение", "изменения", "изменений")}` : "Изменений нет"}
        </span>
        <button type="button" className={styles.ghostButton} disabled={!dirty || saving} onClick={() => setPages(original)}>
          Сбросить
        </button>
        <button type="button" className="btn btn-primary" style={{ minHeight: 44 }} disabled={!dirty || saving} onClick={() => void save()}>
          {saving ? "Сохраняем…" : "Сохранить порядок"}
        </button>
      </div>

      <TeamUploadsConfirmDialog
        open={leaving}
        onOpenChange={setLeaving}
        title="Уйти без сохранения?"
        description="Новый порядок страниц не сохранён. Если уйти сейчас, страницы останутся в прежнем порядке."
        confirmLabel="Уйти без сохранения"
        onConfirm={() => { setLeaving(false); router.push(backHref); }}
      />
    </main>
  );
}
