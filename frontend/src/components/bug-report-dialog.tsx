"use client";

import { useEffect, useRef, useState } from "react";
import * as Dialog from "@radix-ui/react-dialog";
import { AxiosError } from "axios";
import { Bug, Check, Loader2, X } from "lucide-react";
import { localize, useUiLocale } from "@/stores/ui-locale";
import { submitBugReport } from "@/lib/api";
import type { BugReportCategory } from "@/types/types";

// Four, because a fifth would make this a decision rather than a glance. Each
// one is the answer to "where were you when it broke", which is what triage
// needs first and what nobody thinks to write in the description.
const CATEGORIES: { key: BugReportCategory; ru: string; en: string }[] = [
  { key: "page", ru: "Страница не грузится", en: "Page will not load" },
  { key: "chapter", ru: "Ошибка в главе", en: "Problem with a chapter" },
  { key: "site", ru: "Ошибка сайта", en: "Site error" },
  { key: "other", ru: "Другое", en: "Something else" },
];

// The counter is a distraction for the whole length of a normal report, and
// only useful for the person who is about to hit the wall.
const COUNTER_SHOWS_WITHIN = 300;

type Status = "idle" | "sending" | "sent";
type Failure = "none" | "limit" | "unavailable" | "generic";

export function BugReportDialog({
  open,
  onOpenChange,
  maxLength,
  context,
}: {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  maxLength: number;
  /** What the reader was looking at, when the page opening this knows. Shown
   *  rather than attached quietly: it is the one thing we add that the reader
   *  could not have guessed, and seeing it is what stops them retyping it. */
  context?: string;
}) {
  const locale = useUiLocale((state) => state.locale);
  const l = (ru: string, en: string) => localize(locale, ru, en);

  const [category, setCategory] = useState<BugReportCategory>("other");
  const [description, setDescription] = useState("");
  const [contact, setContact] = useState("");
  const [website, setWebsite] = useState("");
  const [status, setStatus] = useState<Status>("idle");
  const [failure, setFailure] = useState<Failure>("none");
  const descriptionRef = useRef<HTMLTextAreaElement>(null);

  // A second report is a second bug, so nothing is carried over. Reset on
  // close rather than on open: clearing the text under a reopening dialog is
  // visible, and someone who closed by accident sees an empty form either way.
  useEffect(() => {
    if (open) return;
    const timer = window.setTimeout(() => {
      setCategory("other");
      setDescription("");
      setContact("");
      setWebsite("");
      setStatus("idle");
      setFailure("none");
    }, 200);
    return () => window.clearTimeout(timer);
  }, [open]);

  const remaining = maxLength - description.length;
  const canSend = description.trim().length > 0 && status !== "sending";

  async function send(event: React.FormEvent) {
    event.preventDefault();
    if (!canSend) return;
    setStatus("sending");
    setFailure("none");
    try {
      await submitBugReport({
        description: description.trim(),
        category,
        contact: contact.trim() || undefined,
        // Read here rather than on mount: the dialog survives navigation, and
        // the page that broke is the one the reader is looking at now.
        page_url: typeof window === "undefined" ? undefined : window.location.href,
        context: context || undefined,
        website: website || undefined,
      });
      setStatus("sent");
    } catch (error) {
      const code = (error as AxiosError).response?.status;
      setFailure(code === 429 ? "limit" : code === 503 ? "unavailable" : "generic");
      setStatus("idle");
    }
  }

  const failureText: Record<Exclude<Failure, "none">, string> = {
    limit: l(
      "Слишком много сообщений подряд. Попробуйте через час.",
      "Too many reports in a row. Please try again in an hour.",
    ),
    unavailable: l(
      "Приём сообщений сейчас недоступен. Попробуйте позже.",
      "Reports cannot be received right now. Please try again later.",
    ),
    generic: l(
      "Не удалось отправить. Проверьте соединение и попробуйте ещё раз.",
      "Could not send. Check your connection and try again.",
    ),
  };

  return (
    <Dialog.Root open={open} onOpenChange={onOpenChange}>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-[90] bg-black/70 backdrop-blur-[2px] data-[state=open]:animate-in data-[state=closed]:animate-out data-[state=closed]:fade-out data-[state=open]:fade-in motion-reduce:animate-none" />
        <Dialog.Content
          className="fixed left-1/2 top-1/2 z-[100] max-h-[calc(100dvh-2rem)] w-[calc(100%-2rem)] max-w-lg -translate-x-1/2 -translate-y-1/2 overflow-y-auto border border-border bg-card p-6 shadow-2xl focus:outline-none sm:p-8"
          onOpenAutoFocus={(event) => {
            // Radix would focus the dialog itself. The first thing anyone does
            // here is type, and the chips have a sensible default already.
            event.preventDefault();
            descriptionRef.current?.focus();
          }}
        >
          <Dialog.Close
            className="absolute right-4 top-4 p-1 text-muted-foreground transition-colors hover:text-foreground"
            aria-label={l("Закрыть", "Close")}
          >
            <X className="h-5 w-5" />
          </Dialog.Close>

          {status === "sent" ? (
            <div className="py-4 text-center">
              <div className="mx-auto flex h-12 w-12 items-center justify-center border border-border bg-secondary">
                <Check className="h-6 w-6 text-foreground" aria-hidden="true" />
              </div>
              <Dialog.Title className="mt-5 text-2xl font-semibold">
                {l("Спасибо, отправлено", "Thank you, it is on its way")}
              </Dialog.Title>
              <Dialog.Description className="mx-auto mt-3 max-w-sm text-sm leading-6 text-muted-foreground">
                {contact.trim()
                  ? l(
                      "Мы прочитаем сообщение и ответим вам, если понадобятся подробности.",
                      "We will read it and get back to you if we need more detail.",
                    )
                  : l(
                      "Мы прочитаем сообщение. Ответить не сможем — контакт не указан.",
                      "We will read it. We cannot reply, though — you left no contact.",
                    )}
              </Dialog.Description>
              <button type="button" className="btn btn-secondary mt-7" onClick={() => onOpenChange(false)}>
                {l("Закрыть", "Close")}
              </button>
            </div>
          ) : (
            <form onSubmit={send}>
              <Dialog.Title className="flex items-center gap-2 pr-8 text-2xl font-semibold">
                <Bug className="h-5 w-5 text-muted-foreground" aria-hidden="true" />
                {l("Сообщить о баге", "Report a bug")}
              </Dialog.Title>
              <Dialog.Description className="mt-3 text-sm leading-6 text-muted-foreground">
                {l(
                  "Опишите, что пошло не так. Чем конкретнее, тем быстрее починим.",
                  "Tell us what went wrong. The more specific, the faster it gets fixed.",
                )}
              </Dialog.Description>

              {/* Spelled out rather than attached quietly. A reader who can see
                  that the chapter and page are already going along does not
                  spend the first line of the description repeating them, and a
                  reader who did not want them named can close the dialog. */}
              {context && (
                <p className="mt-4 border border-border bg-secondary px-3 py-2 text-xs leading-5 text-muted-foreground">
                  {l("Приложим к сообщению:", "Sent along with your report:")}{" "}
                  <span className="text-foreground">{context}</span>
                </p>
              )}

              <fieldset className="mt-6">
                <legend className="text-sm font-medium text-foreground">{l("Что случилось?", "What happened?")}</legend>
                <div className="mt-3 flex flex-wrap gap-2">
                  {CATEGORIES.map((item) => {
                    const active = category === item.key;
                    return (
                      <button
                        key={item.key}
                        type="button"
                        // aria-pressed rather than a radio group: these are four
                        // toggles over one value, and a screen reader is told
                        // which is on without inventing a list to navigate.
                        aria-pressed={active}
                        onClick={() => setCategory(item.key)}
                        className={`border px-3 py-1.5 text-sm transition-colors ${
                          active
                            ? "border-[#8c7966] bg-secondary text-foreground"
                            : "border-border bg-transparent text-muted-foreground hover:border-[#726658] hover:text-foreground"
                        }`}
                        style={{ borderRadius: 2 }}
                      >
                        {l(item.ru, item.en)}
                      </button>
                    );
                  })}
                </div>
              </fieldset>

              <div className="mt-6">
                <label htmlFor="bug-description" className="text-sm font-medium text-foreground">
                  {l("Описание", "Description")}
                </label>
                <textarea
                  id="bug-description"
                  ref={descriptionRef}
                  value={description}
                  onChange={(event) => setDescription(event.target.value.slice(0, maxLength))}
                  maxLength={maxLength}
                  rows={5}
                  required
                  aria-describedby="bug-description-counter"
                  className="input mt-2 block w-full resize-y"
                  placeholder={l(
                    "Например: в главе 12 после 8-й страницы дальше не листается.",
                    "For example: chapter 12 stops turning pages after page 8.",
                  )}
                />
                <p
                  id="bug-description-counter"
                  className="mt-1.5 h-4 text-right text-xs text-muted-foreground"
                  aria-live="polite"
                >
                  {remaining <= COUNTER_SHOWS_WITHIN
                    ? l(`Осталось ${remaining} символов`, `${remaining} characters left`)
                    : ""}
                </p>
              </div>

              <div className="mt-4">
                <label htmlFor="bug-contact" className="text-sm font-medium text-foreground">
                  {l("Контакт для ответа", "Contact for a reply")}{" "}
                  <span className="font-normal text-muted-foreground">{l("— необязательно", "— optional")}</span>
                </label>
                <input
                  id="bug-contact"
                  type="text"
                  value={contact}
                  onChange={(event) => setContact(event.target.value)}
                  maxLength={200}
                  autoComplete="email"
                  className="input mt-2 block w-full"
                  placeholder={l("почта или @телеграм", "e-mail or @telegram")}
                />
              </div>

              {/* Honeypot. Deliberately not sr-only: a screen reader announces
                  sr-only content and its user would dutifully fill this in.
                  Hidden from assistive tech and from the tab order instead. */}
              <div aria-hidden="true" className="hidden">
                <label htmlFor="bug-website">Website</label>
                <input
                  id="bug-website"
                  type="text"
                  tabIndex={-1}
                  autoComplete="off"
                  value={website}
                  onChange={(event) => setWebsite(event.target.value)}
                />
              </div>

              <details className="mt-5 text-sm text-muted-foreground">
                <summary className="cursor-pointer select-none hover:text-foreground">
                  {l("Что будет отправлено вместе с сообщением", "What is sent along with your message")}
                </summary>
                <ul className="mt-2 list-disc space-y-1 pl-5 leading-6">
                  <li>{l("адрес страницы, с которой открыта форма", "the address of the page you opened this from")}</li>
                  <li>{l("название и версия браузера", "your browser name and version")}</li>
                  <li>{l("ваш логин, если вы вошли в аккаунт", "your username, if you are signed in")}</li>
                </ul>
                <p className="mt-2 leading-6">
                  {l(
                    "Сообщение попадает в закрытый чат команды. Больше ничего не собираем.",
                    "The report goes to the team's private chat. Nothing else is collected.",
                  )}
                </p>
              </details>

              {failure !== "none" && (
                <p role="alert" className="mt-5 border border-[var(--danger)] px-3 py-2 text-sm text-[var(--danger)]">
                  {failureText[failure]}
                </p>
              )}

              <div className="mt-6 flex flex-col-reverse gap-3 sm:flex-row sm:justify-end">
                <Dialog.Close className="btn btn-secondary">{l("Отмена", "Cancel")}</Dialog.Close>
                <button type="submit" className="btn btn-primary flex items-center justify-center gap-2" disabled={!canSend}>
                  {status === "sending" && (
                    <Loader2 className="h-4 w-4 animate-spin motion-reduce:animate-none" aria-hidden="true" />
                  )}
                  {status === "sending" ? l("Отправляем…", "Sending…") : l("Отправить", "Send")}
                </button>
              </div>
            </form>
          )}
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
