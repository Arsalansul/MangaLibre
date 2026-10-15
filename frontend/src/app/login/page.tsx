"use client";

import axios from "axios";
import Link from "next/link";
import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { Header } from "@/components/header";
import { completeLegalConsent, fetchMe, loginUser, registerUser } from "@/lib/api";
import type { Token } from "@/types/types";
import { useAuth } from "@/lib/auth";
import { localize, useUiLocale, type UiLocale } from "@/stores/ui-locale";

type Mode = "login" | "register";

export default function LoginPage() {
  const router = useRouter();
  const { isAuthenticated, setAuth } = useAuth();
  const locale = useUiLocale((state) => state.locale);
  const l = (ru: string, en: string) => localize(locale, ru, en);
  const [mode, setMode] = useState<Mode>("login");
  const [username, setUsername] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [termsAccepted, setTermsAccepted] = useState(false);
  const [privacyAccepted, setPrivacyAccepted] = useState(false);
  const [consentToken, setConsentToken] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  useEffect(() => {
    if (new URLSearchParams(window.location.search).get("mode") === "register") setMode("register");
    if (isAuthenticated) router.replace(getSafeReturnPath());
  }, [isAuthenticated, router]);

  const switchMode = (nextMode: Mode) => {
    setMode(nextMode);
    setError(null);
    setPassword("");
    setConfirmPassword("");
    setTermsAccepted(false);
    setPrivacyAccepted(false);
    setConsentToken(null);
  };

  const validate = () => {
    if (consentToken) {
      if (!termsAccepted) return l("Примите Пользовательское соглашение", "Please accept the Terms of Service");
      if (!privacyAccepted) return l("Дайте согласие на обработку персональных данных", "Please consent to personal data processing");
      return null;
    }
    if (!username.trim()) return l("Введите имя пользователя", "Enter your username");
    if (!password) return l("Введите пароль", "Enter your password");
    if (mode === "register" && username.trim().length < 3) return l("Имя должно содержать не менее 3 символов", "Username must be at least 3 characters");
    if (mode === "register" && password.length < 8) return l("Пароль должен содержать не менее 8 символов", "Password must be at least 8 characters");
    if (mode === "register" && !/^\S+@\S+\.\S+$/.test(email.trim())) return l("Введите корректный email", "Enter a valid email address");
    if (mode === "register" && password !== confirmPassword) return l("Пароли не совпадают", "Passwords do not match");
    if (mode === "register" && !termsAccepted) return l("Примите Пользовательское соглашение", "Please accept the Terms of Service");
    if (mode === "register" && !privacyAccepted) return l("Дайте согласие на обработку персональных данных", "Please consent to personal data processing");
    return null;
  };

  const handleSubmit = async (event: React.FormEvent) => {
    event.preventDefault();
    const validationError = validate();
    if (validationError) return setError(validationError);
    setError(null);
    setLoading(true);
    try {
      if (consentToken) {
        const tokens = await completeLegalConsent(consentToken);
        await finishAuthentication(tokens);
        return;
      }
      const cleanUsername = username.trim();
      if (mode === "register") await registerUser({
        username: cleanUsername,
        email: email.trim(),
        password,
        terms_accepted: termsAccepted,
        privacy_accepted: privacyAccepted,
      });
      const result = await loginUser(cleanUsername, password);
      if (result.status === "consent_required") {
        setConsentToken(result.consentToken);
        setPassword("");
        setTermsAccepted(false);
        setPrivacyAccepted(false);
        return;
      }
      await finishAuthentication(result.tokens);
    } catch (caught) {
      localStorage.removeItem("access_token");
      localStorage.removeItem("refresh_token");
      setError(toLocalizedAuthError(caught, locale));
    } finally {
      setLoading(false);
    }
  };

  const finishAuthentication = async (tokens: Token) => {
      localStorage.setItem("access_token", tokens.access_token);
      localStorage.setItem("refresh_token", tokens.refresh_token);
      const user = await fetchMe();
      setAuth(user, tokens);
      const returnPath = getSafeReturnPath();
      router.replace(user.recommendation_onboarding_pending
        ? `/onboarding/recommendations?next=${encodeURIComponent(returnPath)}`
        : returnPath);
  };

  const cancelConsent = () => {
    setConsentToken(null);
    setTermsAccepted(false);
    setPrivacyAccepted(false);
    setError(null);
  };

  return (
    <div className="min-h-[100dvh]">
      <Header />
      <main className="mx-auto max-w-md px-4 py-12 sm:py-20">
        <section className="card p-6 sm:p-8" aria-labelledby="auth-title">
          <p className="mb-2 text-sm text-primary">{l("Личный кабинет", "Reader account")}</p>
          <h1 id="auth-title" className="mb-2 text-3xl font-semibold">{consentToken ? l("Подтвердите документы", "Review and accept") : mode === "login" ? l("С возвращением", "Welcome back") : l("Создать аккаунт", "Create an account")}</h1>
          <p className="mb-7 text-sm text-muted-foreground">{consentToken ? l("Для продолжения входа подтвердите актуальные документы.", "Accept the current documents to continue signing in.") : mode === "login" ? l("Продолжайте читать с того места, где остановились.", "Continue reading where you left off.") : l("Сохраняйте тайтлы и прогресс чтения.", "Save titles and reading progress.")}</p>

          {!consentToken && <div className="mb-6 grid grid-cols-2 border border-border p-1" role="tablist" aria-label={l("Режим авторизации", "Authentication mode")}>
            {(["login", "register"] as const).map((item) => (
              <button key={item} type="button" role="tab" aria-selected={mode === item} className={`btn text-sm ${mode === item ? "btn-primary" : ""}`} onClick={() => switchMode(item)} disabled={loading}>
                {item === "login" ? l("Вход", "Sign in") : l("Регистрация", "Register")}
              </button>
            ))}
          </div>}

          <form onSubmit={handleSubmit} className="space-y-4" noValidate>
            {!consentToken && <>
            <AuthField label={l("Имя пользователя", "Username")} name="username" value={username} onChange={setUsername} autoComplete="username" minLength={mode === "register" ? 3 : 1} disabled={loading} />
            {mode === "register" && <AuthField label="Email" name="email" type="email" value={email} onChange={setEmail} autoComplete="email" disabled={loading} />}
            <AuthField label={l("Пароль", "Password")} name="password" type="password" value={password} onChange={setPassword} autoComplete={mode === "login" ? "current-password" : "new-password"} minLength={mode === "register" ? 8 : 1} disabled={loading} hint={mode === "register" ? l("Не менее 8 символов", "At least 8 characters") : undefined} />
            {mode === "login" && (
              <div className="-mt-1 text-right">
                <Link href="/forgot-password" className="text-sm text-[var(--link)] hover:underline">
                  {l("Забыли пароль?", "Forgot your password?")}
                </Link>
              </div>
            )}
            {mode === "register" && <AuthField label={l("Повторите пароль", "Confirm password")} name="confirm-password" type="password" value={confirmPassword} onChange={setConfirmPassword} autoComplete="new-password" minLength={8} disabled={loading} />}
            </>}
            {(mode === "register" || consentToken) && (
              <div className="space-y-3">
                <ConsentCheckbox checked={termsAccepted} onChange={setTermsAccepted} disabled={loading}>
                  {l("Я принимаю ", "I accept the ")}
                  <Link href="/terms" target="_blank" rel="noopener noreferrer" className="text-[var(--link)] hover:underline">
                    {l("Пользовательское соглашение", "Terms of Service")}
                  </Link>
                </ConsentCheckbox>
                <ConsentCheckbox checked={privacyAccepted} onChange={setPrivacyAccepted} disabled={loading}>
                  {l("Я даю согласие на обработку персональных данных в соответствии с ", "I consent to personal data processing in accordance with the ")}
                  <Link href="/privacy" target="_blank" rel="noopener noreferrer" className="text-[var(--link)] hover:underline">
                    {l("Политикой конфиденциальности", "Privacy Policy")}
                  </Link>
                </ConsentCheckbox>
              </div>
            )}
            {error && <div role="alert" className="border border-red-900/70 bg-red-950/30 px-3 py-2 text-sm text-red-300">{error}</div>}
            <button type="submit" className="btn btn-primary w-full" disabled={loading} aria-busy={loading}>{loading ? l("Подождите…", "Please wait…") : consentToken ? l("Принять и войти", "Accept and sign in") : mode === "login" ? l("Войти", "Sign in") : l("Создать аккаунт", "Create account")}</button>
            {consentToken && <button type="button" className="btn btn-secondary w-full" onClick={cancelConsent} disabled={loading}>{l("Отмена", "Cancel")}</button>}
          </form>
        </section>
      </main>
    </div>
  );
}

function ConsentCheckbox({ checked, onChange, disabled, children }: { checked: boolean; onChange: (checked: boolean) => void; disabled: boolean; children: React.ReactNode }) {
  return (
    <label className="flex cursor-pointer items-start gap-3 text-sm text-muted-foreground">
      <input type="checkbox" checked={checked} onChange={(event) => onChange(event.target.checked)} disabled={disabled} className="mt-1 h-4 w-4 shrink-0" />
      <span>{children}</span>
    </label>
  );
}

function AuthField({ label, hint, name, type = "text", value, onChange, ...props }: { label: string; hint?: string; name: string; type?: string; value: string; onChange: (value: string) => void } & Omit<React.InputHTMLAttributes<HTMLInputElement>, "name" | "type" | "value" | "onChange">) {
  return <label className="block text-sm"><span className="mb-1.5 block text-muted-foreground">{label}</span><input {...props} name={name} type={type} value={value} onChange={(event) => onChange(event.target.value)} required className="input w-full" />{hint && <span className="mt-1 block text-xs text-muted-foreground">{hint}</span>}</label>;
}

function getSafeReturnPath() {
  if (typeof window === "undefined") return "/";
  const next = new URLSearchParams(window.location.search).get("next");
  return next?.startsWith("/") && !next.startsWith("//") ? next : "/";
}

function toLocalizedAuthError(error: unknown, locale: UiLocale) {
  const fallback = localize(locale, "Не удалось выполнить запрос. Попробуйте ещё раз.", "The request failed. Please try again.");
  if (!axios.isAxiosError(error)) return fallback;
  if (!error.response) return localize(locale, "Нет соединения с сервером.", "Could not connect to the server.");
  const rawDetail = error.response.data?.detail;
  const detail = typeof rawDetail === "string" ? rawDetail : "";
  const known: Record<string, [string, string]> = {
    "Имя пользователя уже занято": ["Имя пользователя уже занято", "This username is already taken"],
    "Email уже зарегистрирован": ["Этот email уже зарегистрирован", "This email is already registered"],
    "Неверное имя пользователя или пароль": ["Неверное имя пользователя или пароль", "Invalid username or password"],
    "Аккаунт деактивирован": ["Аккаунт деактивирован", "This account is deactivated"],
  };
  if (known[detail]) return localize(locale, ...known[detail]);
  if (Array.isArray(rawDetail)) {
    const messages = rawDetail.map((item) => typeof item?.msg === "string" ? item.msg : "").filter(Boolean);
    if (messages.length) return locale === "ru" ? messages.join(". ") : "Please check the highlighted fields.";
  }
  return fallback;
}
