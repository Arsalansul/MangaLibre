"use client";

import * as Dialog from "@radix-ui/react-dialog";
import Link from "next/link";
import { LogIn, UserPlus, X } from "lucide-react";
import { localize, useUiLocale } from "@/stores/ui-locale";

export function AuthPromptDialog({ open, onOpenChange, returnTo }: { open: boolean; onOpenChange: (open: boolean) => void; returnTo: string }) {
  const locale = useUiLocale((state) => state.locale);
  const l = (ru: string, en: string) => localize(locale, ru, en);
  const next = encodeURIComponent(returnTo);

  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-[90] bg-black/70 backdrop-blur-[2px] data-[state=open]:animate-in data-[state=closed]:animate-out data-[state=closed]:fade-out data-[state=open]:fade-in" />
        <Dialog.Content className="fixed left-1/2 top-1/2 z-[100] w-[calc(100%-2rem)] max-w-md -translate-x-1/2 -translate-y-1/2 border border-border bg-card p-6 shadow-2xl focus:outline-none sm:p-8">
          <Dialog.Close className="absolute right-4 top-4 p-1 text-muted-foreground transition-colors hover:text-foreground" aria-label={l("Закрыть", "Close")}><X className="h-5 w-5" /></Dialog.Close>
          <Dialog.Title className="pr-8 text-2xl font-semibold">{l("Продолжите с аккаунтом", "Continue with an account")}</Dialog.Title>
          <Dialog.Description className="mt-3 text-sm leading-6 text-muted-foreground">{l("Войдите или создайте аккаунт, чтобы сохранить это действие.", "Sign in or create an account to save this action.")}</Dialog.Description>
          <div className="mt-7 grid gap-3 sm:grid-cols-2">
            <Link href={`/login?next=${next}`} className="btn btn-primary flex items-center justify-center gap-2"><LogIn className="h-4 w-4" />{l("Войти", "Sign in")}</Link>
            <Link href={`/login?mode=register&next=${next}`} className="btn btn-secondary flex items-center justify-center gap-2"><UserPlus className="h-4 w-4" />{l("Создать аккаунт", "Create account")}</Link>
          </div>
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
