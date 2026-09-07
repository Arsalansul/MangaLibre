"use client";

import { useEffect, useId, useRef, useState } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { X } from "lucide-react";
import styles from "../app/team/[slug]/uploads/team-uploads.module.css";

interface ConfirmDialogProps {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  title: string;
  description: string;
  confirmLabel: string;
  /** When set, the confirm button stays disabled until this exact string is typed. */
  typedConfirmation?: { value: string; label: string };
  busy?: boolean;
  error?: string;
  onConfirm: () => void;
}

/**
 * One `role="alertdialog"` on the dialog we already ship covers every
 * destructive confirmation here; a second radix package would not add anything.
 */
export function TeamUploadsConfirmDialog({
  open,
  onOpenChange,
  title,
  description,
  confirmLabel,
  typedConfirmation,
  busy = false,
  error,
  onConfirm,
}: ConfirmDialogProps) {
  const headingId = useId();
  const bodyId = useId();
  const inputRef = useRef<HTMLInputElement>(null);
  const [typed, setTyped] = useState("");

  useEffect(() => { if (open) setTyped(""); }, [open]);

  const matched = !typedConfirmation || typed.trim() === typedConfirmation.value;

  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-[90] bg-black/70 backdrop-blur-[2px]" />
        <Dialog.Content
          role="alertdialog"
          aria-labelledby={headingId}
          aria-describedby={bodyId}
          className="fixed left-1/2 top-1/2 z-[100] w-[calc(100%-2rem)] max-w-lg -translate-x-1/2 -translate-y-1/2 border border-border bg-card p-6 shadow-2xl focus:outline-none sm:p-8"
          onOpenAutoFocus={(event) => {
            if (!typedConfirmation) return;
            event.preventDefault();
            inputRef.current?.focus();
          }}
        >
          <Dialog.Close className="absolute right-4 top-4 p-1 text-muted-foreground transition-colors hover:text-foreground" aria-label="Закрыть">
            <X className="h-5 w-5" />
          </Dialog.Close>
          <Dialog.Title id={headingId} className="pr-8 text-2xl font-semibold">{title}</Dialog.Title>
          <Dialog.Description id={bodyId} className="mt-3 text-sm leading-6 text-muted-foreground">{description}</Dialog.Description>

          {typedConfirmation && (
            <label className={styles.field} style={{ marginTop: 20 }}>
              {typedConfirmation.label}
              <input
                ref={inputRef}
                className={`input ${styles.confirmInput}`}
                value={typed}
                autoComplete="off"
                onChange={(event) => setTyped(event.target.value)}
              />
            </label>
          )}

          {error && <p role="alert" className={styles.saveError} style={{ marginTop: 16 }}>{error}</p>}

          <div className={styles.dialogFooter}>
            <button type="button" className="btn btn-secondary" onClick={() => onOpenChange(false)}>Отмена</button>
            <button type="button" className="btn btn-danger" disabled={!matched || busy} onClick={onConfirm}>
              {busy ? "Удаляем…" : confirmLabel}
            </button>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
