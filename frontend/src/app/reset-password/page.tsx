"use client";

import axios from "axios";
import Link from "next/link";
import { useEffect, useState } from "react";
import { Header } from "@/components/header";
import { confirmPasswordReset } from "@/lib/api";
import { localize, useUiLocale, type UiLocale } from "@/stores/ui-locale";

export default function ResetPasswordPage() {
  const locale = useUiLocale((state) => state.locale);
  const l = (ru: string, en: string) => localize(locale, ru, en);
  const [token, setToken] = useState("");
  const [password, setPassword] = useState("");
  const [confirmation, setConfirmation] = useState("");
  const [loading, setLoading] = useState(false);
  const [complete, setComplete] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setToken(new URLSearchParams(window.location.search).get("token") || "");
  }, []);

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (password.length < 8) return setError(l("Пароль должен содержать не менее 8 символов.", "Password must contain at least 8 characters."));
    if (password !== confirmation) return setError(l("Пароли не совпадают.", "Passwords do not match."));
    if (!token) return setError(l("В ссылке отсутствует токен восстановления.", "The recovery token is missing from this link."));
    setError(null);
    setLoading(true);
    try {
      await confirmPasswordReset(token, password);
      setComplete(true);
      setPassword("");
      setConfirmation("");
    } catch (caught) {
      setError(confirmError(caught, locale));
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="min-h-[100dvh]">
      <Header />
      <main className="mx-auto max-w-md px-4 py-12 sm:py-20">
        <section className="card p-6 sm:p-8" aria-labelledby="new-password-title">
          <p className="mb-2 text-sm text-[var(--link)]">{l("Безопасность аккаунта", "Account security")}</p>
          <h1 id="new-password-title" className="mb-2 text-3xl font-semibold">
            {complete ? l("Пароль изменён", "Password changed") : l("Новый пароль", "Choose a new password")}
          </h1>
          {complete ? (
            <div aria-live="polite">
              <p className="mb-6 text-sm leading-relaxed text-muted-foreground">
                {l("Все прежние сеансы завершены. Войдите с новым паролем.", "All previous sessions have ended. Sign in with your new password.")}
              </p>
              <Link href="/login" className="btn btn-primary block w-full text-center active:translate-y-px">
                {l("Войти", "Sign in")}
              </Link>
            </div>
          ) : (
            <>
              <p className="mb-7 text-sm leading-relaxed text-muted-foreground">
                {l("Используйте не менее 8 символов. Ссылка сработает только один раз.", "Use at least 8 characters. The link can only be used once.")}
              </p>
              <form onSubmit={submit} className="space-y-4" noValidate>
                <PasswordField label={l("Новый пароль", "New password")} name="password" value={password} onChange={setPassword} disabled={loading} />
                <PasswordField label={l("Повторите пароль", "Confirm password")} name="password-confirmation" value={confirmation} onChange={setConfirmation} disabled={loading} />
                {error && <div role="alert" className="border border-red-900/70 bg-red-950/30 px-3 py-2 text-sm text-red-300">{error}</div>}
                <button type="submit" className="btn btn-primary w-full active:translate-y-px" disabled={loading || !token} aria-busy={loading}>
                  {loading ? l("Сохраняем…", "Saving…") : l("Сохранить пароль", "Save password")}
                </button>
              </form>
            </>
          )}
        </section>
      </main>
    </div>
  );
}

function PasswordField({ label, name, value, onChange, disabled }: { label: string; name: string; value: string; onChange: (value: string) => void; disabled: boolean }) {
  return (
    <label className="block text-sm">
      <span className="mb-1.5 block text-muted-foreground">{label}</span>
      <input className="input w-full" name={name} type="password" autoComplete="new-password" minLength={8} maxLength={128} value={value} onChange={(event) => onChange(event.target.value)} required disabled={disabled} />
    </label>
  );
}

function confirmError(error: unknown, locale: UiLocale) {
  if (axios.isAxiosError(error)) {
    if (!error.response) return localize(locale, "Нет соединения с сервером.", "Could not connect to the server.");
    if (error.response.status === 400) return localize(locale, "Ссылка недействительна или устарела. Запросите новую.", "This link is invalid or expired. Request a new one.");
  }
  return localize(locale, "Не удалось изменить пароль. Попробуйте ещё раз.", "Could not change the password. Please try again.");
}
