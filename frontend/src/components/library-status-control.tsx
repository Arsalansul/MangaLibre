"use client";

import * as DropdownMenu from "@radix-ui/react-dropdown-menu";
import { BookmarkPlus, Check, ChevronDown, LoaderCircle, Trash2, X } from "lucide-react";
import { usePathname, useSearchParams } from "next/navigation";
import { useState } from "react";
import { AuthPromptDialog } from "@/components/auth-prompt-dialog";
import { useAuth } from "@/lib/auth";
import { useLibraryEntry, useLibraryTitleMutation } from "@/lib/library-state";
import { LIBRARY_STATUS_LABELS, type LibraryStatus } from "@/types/types";
import { localize, useUiLocale } from "@/stores/ui-locale";
import styles from "./library-status-control.module.css";

const STATUSES: LibraryStatus[] = ["reading", "plan_to_read", "completed", "on_hold", "dropped"];
const EN: Record<LibraryStatus, string> = { reading: "Reading", plan_to_read: "Plan to read", completed: "Completed", on_hold: "On hold", dropped: "Dropped" };

type Props = { titleId: number; title?: string; variant?: "card" | "button"; compactOnMobile?: boolean; menuAlign?: "start" | "end"; returnTo?: string };

export function LibraryStatusControl({ titleId, title, variant = "card", compactOnMobile = false, menuAlign = "start", returnTo }: Props) {
  const { isAuthenticated } = useAuth();
  const locale = useUiLocale((state) => state.locale);
  const pathname = usePathname();
  const params = useSearchParams();
  const [authOpen, setAuthOpen] = useState(false);
  const [open, setOpen] = useState(false);
  const [error, setError] = useState(false);
  const [notice, setNotice] = useState("");
  const { entry, isPending, isLoading, isError, refetch } = useLibraryEntry(titleId);
  const { statusMutation, removeMutation } = useLibraryTitleMutation(titleId);
  const labels = locale === "en" ? EN : LIBRARY_STATUS_LABELS;
  const currentReturnTo = returnTo ?? `${pathname}${params.size ? `?${params}` : ""}`;
  const currentLabel = entry ? labels[entry.status] : localize(locale, "В библиотеку", "Add to library");
  const namedTitle = title ? ` «${title}»` : "";
  const stateLoading = isAuthenticated && isLoading;
  const busy = isPending || stateLoading;
  const guard = () => { if (isAuthenticated) return true; setAuthOpen(true); return false; };
  const selectStatus = (status: LibraryStatus) => {
    if (!guard()) return;
    setError(false); setNotice("");
    statusMutation.mutate(status, {
      onSuccess: () => { setOpen(false); setNotice(localize(locale, `Статус: ${labels[status]}`, `Status: ${labels[status]}`)); },
      onError: () => setError(true),
    });
  };
  const remove = () => {
    setError(false); setNotice("");
    removeMutation.mutate(undefined, {
      onSuccess: () => { setOpen(false); setNotice(localize(locale, "Удалено из библиотеки", "Removed from library")); },
      onError: () => setError(true),
    });
  };
  const onTriggerClick = (event: React.MouseEvent) => {
    if (isError) { event.preventDefault(); void refetch(); }
    else if (!isAuthenticated) { event.preventDefault(); setAuthOpen(true); }
  };
  const label = stateLoading ? localize(locale, `Загружаем статус${namedTitle}`, `Loading status${namedTitle}`) : isError ? localize(locale, `Повторить загрузку статуса${namedTitle}`, `Retry loading status${namedTitle}`) : `${currentLabel}${namedTitle}`;
  const trigger = variant === "card" ? (
    <button type="button" className={`${styles.cardTrigger} ${entry ? styles.cardTriggerActive : ""}`} aria-label={label} title={currentLabel} disabled={busy} aria-busy={busy} onClick={onTriggerClick}>
      {busy ? <LoaderCircle className={styles.spinner} aria-hidden /> : entry ? <Check aria-hidden /> : <BookmarkPlus aria-hidden />}{entry && <span>{currentLabel}</span>}
    </button>
  ) : (
    <button type="button" className="btn btn-secondary inline-flex min-h-11 items-center gap-2" disabled={busy} aria-busy={busy} aria-label={label} onClick={onTriggerClick}>
      {busy ? <LoaderCircle className={`${styles.spinner} h-4 w-4`} aria-hidden /> : entry ? <Check className="h-4 w-4" aria-hidden /> : <BookmarkPlus className="h-4 w-4" aria-hidden />}
      <span className={compactOnMobile ? "sr-only sm:not-sr-only" : undefined}>{currentLabel}</span>{isAuthenticated && <ChevronDown className="h-4 w-4" aria-hidden />}
    </button>
  );

  return <>
    <DropdownMenu.Root open={isAuthenticated ? open : false} onOpenChange={(next) => { if (next && isError) { void refetch(); return; } if (next && !guard()) return; setOpen(next); }}>
      <DropdownMenu.Trigger asChild>{trigger}</DropdownMenu.Trigger>
      <DropdownMenu.Portal><DropdownMenu.Content data-library-status-menu className={styles.menu} sideOffset={8} align={menuAlign} collisionPadding={12} aria-label={localize(locale, "Статус чтения", "Reading status")}>
        <div className={styles.mobileHandle} aria-hidden /><DropdownMenu.Item className={styles.mobileClose} aria-label={localize(locale, "Закрыть", "Close")} onSelect={() => setOpen(false)}><X aria-hidden /></DropdownMenu.Item>
        <DropdownMenu.Label className={styles.heading}>{localize(locale, "Статус чтения", "Reading status")}</DropdownMenu.Label>{title && <p className={styles.title}>{title}</p>}
        <DropdownMenu.RadioGroup value={entry?.status ?? ""}>{STATUSES.map((status) => <DropdownMenu.RadioItem key={status} value={status} className={`${styles.item} ${entry?.status === status ? styles.selected : ""}`} disabled={isPending} onSelect={(event) => { event.preventDefault(); selectStatus(status); }}><span className={styles.check}>{entry?.status === status && <Check aria-hidden />}</span><span>{labels[status]}</span></DropdownMenu.RadioItem>)}</DropdownMenu.RadioGroup>
        {entry && <><DropdownMenu.Separator className={styles.separator} /><DropdownMenu.Item className={`${styles.item} ${styles.remove}`} disabled={isPending} onSelect={(event) => { event.preventDefault(); remove(); }}><span className={styles.check}><Trash2 aria-hidden /></span><span>{localize(locale, "Удалить из библиотеки", "Remove from library")}</span></DropdownMenu.Item></>}
        {error && <p className={styles.error} role="alert">{localize(locale, "Не удалось изменить статус. Попробуйте ещё раз.", "Could not change status. Please try again.")}</p>}
      </DropdownMenu.Content></DropdownMenu.Portal>
    </DropdownMenu.Root>
    <AuthPromptDialog open={authOpen} onOpenChange={setAuthOpen} returnTo={currentReturnTo} /><span className="sr-only" role="status" aria-live="polite">{notice}</span>
  </>;
}
