"use client";

import { ImageOff, LoaderCircle, RotateCw } from "lucide-react";
import { useCallback, useEffect, useRef, useState } from "react";

// Most of the page images that fail on a phone are not pages that are gone:
// they are one bad moment on a mobile connection, and the reader's only repair
// was reloading the whole route. So each one is asked for again -- a short
// backoff covers a source that was momentarily busy or rate-limited, and the
// listeners below cover the longer outages a timer would sleep through. What
// survives all of that gets the card at the foot of this file.
//
// WebKit remembers a failed image request more aggressively than Chromium.
// Remounting an <img> with the same src can therefore replay the failed entry
// after an iPhone has regained its connection -- even a full page reload can
// keep showing the hole until Safari's cache is cleared. Our image relays can
// safely take an otherwise ignored query parameter, so retries get a fresh URL.
// Third-party and presigned URLs stay byte-for-byte intact: adding a query to a
// signed bucket URL would invalidate its signature.
const RETRY_DELAYS_MS = [400, 1200, 3000];
const RETRYABLE_IMAGE_PATH = /^\/api\/(?:mangadex|mwx|nyora)\/images\//;

function retrySource(src: string, attempt: number, retryKey: string) {
  if (attempt === 0 || typeof window === "undefined") return src;
  try {
    const url = new URL(src, window.location.href);
    if (!RETRYABLE_IMAGE_PATH.test(url.pathname)) return src;
    url.searchParams.set("ml_retry", `${retryKey}-${attempt}`);
    return url.toString();
  } catch {
    return src;
  }
}

interface Props {
  src: string;
  alt: string;
  loading: "eager" | "lazy";
  decoding: "sync" | "async";
  /** "Страница не загрузилась" — the one line the card says. */
  failedLabel: string;
  /** "Загрузить снова" — the button's visible text, and its accessible name. */
  retryLabel: string;
  /** Refreshes chapter metadata when a signed page URL may have expired. */
  refreshSource?: () => Promise<string | null>;
}

export function ReaderPageImage({ src, alt, loading, decoding, failedLabel, retryLabel, refreshSource }: Props) {
  const [attempt, setAttempt] = useState(0);
  const [activeSource, setActiveSource] = useState(src);
  // Different for every mount, so reloading the document cannot collide with
  // failed retry URLs retained in Safari's in-memory cache.
  const [retryKey] = useState(() => Math.random().toString(36).slice(2));
  // Out of automatic attempts: the card is showing and this page is now waiting
  // for the reader, the network, or the tab to come back.
  const [exhausted, setExhausted] = useState(false);
  const [retrying, setRetrying] = useState(false);
  const timer = useRef<number | null>(null);
  const retryInFlight = useRef(false);

  const clearTimer = () => {
    if (timer.current !== null) window.clearTimeout(timer.current);
    timer.current = null;
  };

  useEffect(() => clearTimer, []);
  useEffect(() => setActiveSource(src), [src]);

  const retry = useCallback(async () => {
    if (retryInFlight.current) return;
    retryInFlight.current = true;
    // `exhausted` deliberately stays: the card holds its place and swaps the
    // button for a spinner, so a retry that fails again reads as an answer
    // rather than as a click that did nothing.
    setRetrying(true);
    try {
      // MWX and Nyora page links are signed and can expire while a phone has
      // suspended this tab. Repeating that URL can never succeed, so ask the
      // chapter endpoint for a newly signed one before remounting the image.
      const refreshedSource = await refreshSource?.();
      if (refreshedSource) setActiveSource(refreshedSource);
    } catch {
      // A metadata refresh is best-effort. Remounting the original URL still
      // repairs ordinary network failures and the same-origin relays below
      // receive a cache-busting query parameter.
    }
    setAttempt((value) => value + 1);
    retryInFlight.current = false;
  }, [refreshSource]);

  const handleError = useCallback(() => {
    setRetrying(false);
    const delay = RETRY_DELAYS_MS[attempt];
    // Past the end of the ladder, which is also where every manual retry lands:
    // one honest attempt per press, rather than a fresh burst of three.
    if (delay === undefined) {
      setExhausted(true);
      return;
    }
    clearTimer();
    timer.current = window.setTimeout(() => setAttempt((value) => value + 1), delay);
  }, [attempt]);

  const handleLoad = useCallback(() => {
    setRetrying(false);
    setExhausted(false);
  }, []);

  // Both signals are edge-triggered, which is what makes them safe to retry on:
  // the connection returning, and the reader coming back to a tab they left --
  // on a phone, switching away and back is what a stalled chapter gets. An
  // observer on the element itself would be the obvious third, but a failed
  // page the reader is looking at is intersecting already, so it would spin.
  useEffect(() => {
    if (!exhausted || retrying) return;
    const onVisible = () => { if (document.visibilityState === "visible") retry(); };
    window.addEventListener("online", retry);
    document.addEventListener("visibilitychange", onVisible);
    return () => {
      window.removeEventListener("online", retry);
      document.removeEventListener("visibilitychange", onVisible);
    };
  }, [exhausted, retrying, retry]);

  return (
    <>
      <img
        key={attempt}
        src={retrySource(activeSource, attempt, retryKey)}
        alt={alt}
        className={exhausted ? "hidden" : "block h-auto w-full"}
        // Laziness has done its job by the time anything here has failed, and
        // every attempt after the first is a deliberate one. It also has to be
        // eager to work at all once the card is up: this element is then
        // display:none, and a lazy image that is not displayed never meets the
        // viewport that would trigger it.
        loading={attempt === 0 ? loading : "eager"}
        decoding={decoding}
        onError={handleError}
        onLoad={handleLoad}
      />
      {exhausted && (
        // No background of its own, which is what lets one markup serve both
        // reading modes: page by page it inherits the card's paper, and as a
        // strip it inherits the white the slices sit on. The reserved height
        // matches the figure's, so a hole that fills in does not jump the page
        // the reader is on. Deliberately not role="status": twenty of these in
        // one chapter would announce over each other.
        <div className="flex min-h-[35vh] flex-col items-center justify-center gap-4 px-6 text-center">
          <ImageOff className="h-7 w-7 text-[#8c7f6b]" aria-hidden />
          <p className="text-sm text-[#5d554a]">{failedLabel}</p>
          <button
            type="button"
            onClick={retry}
            disabled={retrying}
            className="inline-flex h-11 items-center gap-2 border border-[#6b5e4e] px-5 text-sm font-medium text-[#171513] hover:bg-black/5 focus-visible:outline focus-visible:outline-2 focus-visible:outline-offset-4 focus-visible:outline-[#8e271f] disabled:cursor-default disabled:opacity-60"
          >
            {retrying
              ? <LoaderCircle className="h-4 w-4 animate-spin motion-reduce:animate-none" aria-hidden />
              : <RotateCw className="h-4 w-4" aria-hidden />}
            {retryLabel}
            {/* Which page this button belongs to, for a reader who cannot see
                which hole it is sitting in. Said here rather than in an
                aria-label, which would replace the visible text instead of
                extending it and leave the accessible name not containing it. */}
            <span className="sr-only">{alt}</span>
          </button>
        </div>
      )}
    </>
  );
}
