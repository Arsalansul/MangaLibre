"use client";

import { useState } from "react";
import { usePathname } from "next/navigation";
import { useQuery } from "react-query";
import { Bug } from "lucide-react";
import { localize, useUiLocale } from "@/stores/ui-locale";
import { fetchBugReportConfig } from "@/lib/api";
import { BugReportDialog } from "@/components/bug-report-dialog";

/**
 * The permanent way in to the bug form.
 *
 * Floating rather than a footer link because the footer is below a catalogue
 * page that keeps loading more rows, and on the reader there is no footer at
 * all -- which is exactly where things break.
 *
 * Not rendered on the reader, though. The reader owns the viewport and already
 * has a fixed bar along the bottom edge (reader-pages.tsx, z-50, 76px), so a
 * floating button there would either sit on top of the controls or shift
 * whenever a side panel opens. The reader gets its own entry point, placed
 * where it can see immersive mode and the chapter being read.
 */
export function BugReportButton() {
  const pathname = usePathname();
  const locale = useUiLocale((state) => state.locale);
  const l = (ru: string, en: string) => localize(locale, ru, en);
  const [open, setOpen] = useState(false);

  const onReader = pathname.startsWith("/read/");
  // Asked once per session: a deploy with no Telegram bot should show no button
  // rather than one that answers 503. `retry: false` because a failed ask is
  // itself the answer -- no button.
  const { data: config } = useQuery(["bug-report-config"], fetchBugReportConfig, {
    enabled: !onReader,
    staleTime: Infinity,
    retry: false,
  });

  if (onReader || !config?.enabled) return null;

  return (
    <>
      <button
        type="button"
        onClick={() => setOpen(true)}
        aria-label={l("Сообщить о баге", "Report a bug")}
        // z-45: above the page, below the header's dropdowns (z-50) and far
        // below the modal layer (z-90/z-100) it opens.
        // The bottom inset clears the iPhone home indicator, which otherwise
        // sits right on top of the button.
        // Not .btn-secondary: its --border is 1.7:1 against the page, and a
        // control floating over arbitrary content is exactly the case WCAG
        // 1.4.11 asks 3:1 for. #726658 is 3.34:1 and still reads as the same
        // muted frame the rest of the site uses.
        className="btn fixed right-4 z-[45] flex h-12 w-12 items-center justify-center gap-2 border border-[#726658] bg-secondary !px-0 text-foreground shadow-lg hover:border-[#8c7966] hover:bg-muted sm:h-auto sm:w-auto sm:!px-4"
        style={{ bottom: "calc(1rem + env(safe-area-inset-bottom))" }}
      >
        <Bug className="h-5 w-5 shrink-0" aria-hidden="true" />
        {/* Phones have no room for the label and the icon is the known one for
            this; anything wider gets the words, which is what makes a button
            pressed rather than guessed at. */}
        <span className="hidden sm:inline">{l("Баг", "Bug")}</span>
      </button>

      <BugReportDialog open={open} onOpenChange={setOpen} maxLength={config.max_length} />
    </>
  );
}
