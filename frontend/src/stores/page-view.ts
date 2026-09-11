"use client";

import { create } from "zustand";

/** How a chapter's pages are stacked: discrete sheets, or one unbroken strip. */
export type PageView = "pages" | "strip";

/**
 * Two kinds of book, and they are read differently enough to need two answers.
 *
 * A webtoon is drawn as one tall strip and cut into files only because files
 * have to end somewhere; the cuts are ours, not the author's, and a gap on one
 * of them lands in the middle of a drawing. Manga pages are whole sheets and
 * every boundary is deliberate. So a reader who wants webtoons glued has not
 * thereby said anything about manga, and one global preference would be wrong
 * for half of what they open. The catalogue's `type` says which kind a title
 * is, and a choice is remembered against the kind: set it once on any manhwa
 * and every manhwa follows.
 */
export type PageViewKind = "manga" | "webtoon";

/** What a kind is shown as until the reader says otherwise. */
const DEFAULTS: Record<PageViewKind, PageView> = { manga: "pages", webtoon: "strip" };

const STORAGE_KEY = "reader_page_view";

/** Rows carry a free-text `type`, and most of the catalogue's is `manga` or null. */
export function pageViewKind(type: string | null | undefined): PageViewKind {
  return type === "manhwa" || type === "manhua" ? "webtoon" : "manga";
}

interface PageViewState {
  /** Only what the reader actually chose; everything else falls to DEFAULTS. */
  chosen: Partial<Record<PageViewKind, PageView>>;
  hydrated: boolean;
  setView: (kind: PageViewKind, view: PageView) => void;
  load: () => void;
}

function readStored(): Partial<Record<PageViewKind, PageView>> {
  try {
    const stored = JSON.parse(window.localStorage.getItem(STORAGE_KEY) ?? "{}");
    const chosen: Partial<Record<PageViewKind, PageView>> = {};
    for (const kind of ["manga", "webtoon"] as const) {
      if (stored?.[kind] === "pages" || stored?.[kind] === "strip") chosen[kind] = stored[kind];
    }
    return chosen;
  } catch {
    // Unreadable or unparseable storage means no choice was recorded.
    return {};
  }
}

export const usePageView = create<PageViewState>((set, get) => ({
  chosen: {},
  hydrated: false,
  setView: (kind, view) => {
    const chosen = { ...get().chosen, [kind]: view };
    try {
      window.localStorage.setItem(STORAGE_KEY, JSON.stringify(chosen));
    } catch {
      // Private browsing: the choice still holds for as long as the tab lives.
    }
    set({ chosen, hydrated: true });
  },
  load: () => {
    if (typeof window === "undefined") return;
    set({ chosen: readStored(), hydrated: true });
  },
}));

/** The view a title opens in, plus the setter that remembers a change to it. */
export function useReaderPageView(type: string | null | undefined) {
  const kind = pageViewKind(type);
  const chosen = usePageView((state) => state.chosen[kind]);
  const setView = usePageView((state) => state.setView);
  const load = usePageView((state) => state.load);
  return { kind, view: chosen ?? DEFAULTS[kind], setView, load };
}
