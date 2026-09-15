"use client";

import axios from "axios";
import Link from "next/link";
import { useState } from "react";
import { Header } from "@/components/header";
import { requestPasswordReset } from "@/lib/api";
import { localize, useUiLocale, type UiLocale } from "@/stores/ui-locale";

export default function ForgotPasswordPage() {
  const locale = useUiLocale((state) => state.locale);
  const l = (ru: string, en: string) => localize(locale, ru, en);
  const [email, setEmail] = useState("");
  const [loading, setLoading] = useState(false);
  const [sent, setSent] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    setError(null);
    setLoading(true);
    try {
      await requestPasswordReset(email.trim());
      setSent(true);
    } catch (caught) {
      setError(resetError(caught, locale));
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="min-h-[100dvh]">
      <Header />
      <main className="mx-auto max-w-md px-4 py-12 sm:py-20">
        <section className="card p-6 sm:p-8" aria-labelledby="recovery-title">
          <p className="mb-2 text-sm text-[var(--link)]">{l("Доступ к аккаунту", "Account access")}</p>
          <h1 id="recovery-title" className="mb-2 text-3xl font-semibold">
            {sent ? l("Проверьте почту", "Check your inbox") : l("Восстановить пароль", "Reset your password")}
          </h1>
          {sent ? (
            <div aria-live="polite">
              <p className="mb-6 text-sm leading-relaxed text-muted-foreground">
                {l("Если аккаунт с таким email существует, ссылка для восстановления уже отправлена.", "If an account with this email exists, a recovery link has been sent.")}
              </p>
              <Link href="/login" className="btn btn-secondary block w-full text-center">
                {l("Вернуться ко входу", "Back to sign in")}
              </Link>
            </div>
          ) : (
            <>
              <p className="mb-7 text-sm leading-relaxed text-muted-foreground">
                {l("Введите email аккаунта. Мы отправим одноразовую ссылку на новый пароль.", "Enter your account email. We will send a one-time link for choosing a new password.")}
              </p>
              <form onSubmit={submit} className="space-y-4" noValidate>
                <label className="block text-sm">
                  <span className="mb-1.5 block text-muted-foreground">Email</span>
                  <input className="input w-full" name="email" type="email" autoComplete="email" value={email} onChange={(event) => setEmail(event.target.value)} required disabled={loading} />
                </label>
                {error && <div role="alert" className="border border-red-900/70 bg-red-950/30 px-3 py-2 text-sm text-red-300">{error}</div>}
                <button type="submit" className="btn btn-primary w-full active:translate-y-px" disabled={loading || !email.trim()} aria-busy={loading}>
                  {loading ? l("Отправляем…", "Sending…") : l("Отправить ссылку", "Send link")}
                </button>
                <Link href="/login" className="btn btn-secondary block w-full text-center active:translate-y-px">
                  {l("Отмена", "Cancel")}
                </Link>
              </form>
            </>
          )}
        </section>
      </main>
    </div>
  );
}

function resetError(error: unknown, locale: UiLocale) {
  if (axios.isAxiosError(error)) {
    if (!error.response) return localize(locale, "Нет соединения с сервером.", "Could not connect to the server.");
    if (error.response.status === 429) return localize(locale, "Слишком много запросов. Попробуйте позже.", "Too many requests. Please try again later.");
    if (error.response.status === 503) return localize(locale, "Восстановление пароля сейчас недоступно.", "Password recovery is currently unavailable.");
  }
  return localize(locale, "Не удалось отправить ссылку. Попробуйте ещё раз.", "Could not send the link. Please try again.");
}
