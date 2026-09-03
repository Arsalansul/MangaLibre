"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useState, useEffect } from "react";
import { Menu, User, BookOpen, LogOut, Database } from "lucide-react";
import { useAuth } from "@/lib/auth";
import { SearchAutocomplete } from "@/components/search-autocomplete";
import { UI_LOCALE_LABELS, useTranslations, useUiLocale, type UiLocale } from "@/stores/ui-locale";

export function Header() {
  const router = useRouter();
  const pathname = usePathname();
  const { isAuthenticated, user, logout, loadFromStorage, setUser } = useAuth();
  const { locale, t } = useTranslations();
  const { setLocale, load: loadUiLocale } = useUiLocale();
  const [query, setQuery] = useState("");
  const [mobileOpen, setMobileOpen] = useState(false);

  useEffect(() => {
    loadFromStorage();
    loadUiLocale();
  }, [loadFromStorage, loadUiLocale]);

  useEffect(() => {
    if (isAuthenticated && !user) {
      import("@/lib/api").then(({ fetchMe }) => fetchMe().then(setUser).catch(() => undefined));
    }
  }, [isAuthenticated, setUser, user]);

  useEffect(() => {
    const currentQuery = new URLSearchParams(window.location.search).get("q") ?? "";
    setQuery(pathname === "/search" ? currentQuery : "");
  }, [pathname]);

  const handleSearch = (e: React.FormEvent) => {
    e.preventDefault();
    if (query.trim()) {
      router.push(`/search?q=${encodeURIComponent(query.trim())}`);
    }
  };

  const handleLogout = () => {
    logout();
    router.push("/");
  };

  return (
    <header className="site-header sticky top-0 z-50">
      <div className="mx-auto flex min-h-16 max-w-[1540px] items-center justify-between gap-5 px-4 sm:px-6">
        {/* Logo */}
        <div className="flex shrink-0 items-center gap-8">
          <Link href="/" className="brand-mark" aria-label={t("homeAria")}>
            Manga<span>Libre</span>
          </Link>

          <nav className="hidden items-center gap-6 text-sm lg:flex" aria-label={t("mainNavigation")}>
            <Link href="/catalog" className="nav-link">
              {t("catalog")}
            </Link>
            <Link href="/catalog?sort=rating" className="nav-link">
              {t("popular")}
            </Link>
            <Link href="/library" className="nav-link">
              {t("library")}
            </Link>
          </nav>
        </div>

        {/* Search */}
        <form className="mx-auto hidden w-full max-w-md flex-1 sm:block" onSubmit={handleSearch}>
          <SearchAutocomplete
            value={query}
            onChange={setQuery}
            onSubmit={(value) => router.push(`/search?q=${encodeURIComponent(value)}`)}
            onSelect={(title) => router.push(`/title/${title.id}`)}
            inputClassName="input w-full pl-9 pr-3 py-2 text-sm"
          />
        </form>

        {/* Actions */}
        <div className="flex shrink-0 items-center gap-2 sm:gap-3">
          <label className="language-select hidden xl:flex">
            <span>{t("language")}</span>
            <select
              value={locale}
              onChange={(event) => setLocale(event.target.value as UiLocale)}
              aria-label={t("language")}
            >
              {Object.entries(UI_LOCALE_LABELS).map(([value, label]) => (
                <option key={value} value={value}>{label}</option>
              ))}
            </select>
          </label>
          {isAuthenticated ? (
            <>
              {user?.is_admin && (
                <Link href="/admin/sources" className="header-action" aria-label="Источники">
                  <Database className="w-4 h-4" />
                  <span className="hidden 2xl:inline">Источники</span>
                </Link>
              )}
              <Link href="/profile" className="header-action">
                <User className="w-4 h-4" />
                <span className="hidden sm:inline">{user?.username ?? t("profile")}</span>
              </Link>
              <button onClick={handleLogout} className="header-action" aria-label={t("logout")}>
                <LogOut className="w-4 h-4" />
                <span className="hidden sm:inline">{t("logout")}</span>
              </button>
            </>
          ) : (
            <Link href={`/login?next=${encodeURIComponent(pathname)}`} className="header-action">
              <User className="w-4 h-4" />
              <span className="hidden sm:inline">{t("login")}</span>
            </Link>
          )}
          <button
            className="header-action lg:hidden"
            onClick={() => setMobileOpen((open) => !open)}
            aria-expanded={mobileOpen}
            aria-controls="mobile-navigation"
            aria-label={mobileOpen ? t("closeMenu") : t("openMenu")}
          >
            <Menu className="w-5 h-5" />
          </button>
        </div>
      </div>
      {mobileOpen && (
        <div id="mobile-navigation" className="mobile-navigation lg:hidden">
          <nav aria-label={t("mobileNavigation")}>
            <Link href="/catalog" onClick={() => setMobileOpen(false)}>{t("catalog")}</Link>
            <Link href="/library" onClick={() => setMobileOpen(false)}><BookOpen className="h-4 w-4" />{t("library")}</Link>
          </nav>
          <label className="language-select flex xl:hidden">
            <span>{t("language")}</span>
            <select value={locale} onChange={(event) => setLocale(event.target.value as UiLocale)} aria-label={t("language")}>
              {Object.entries(UI_LOCALE_LABELS).map(([value, label]) => (
                <option key={value} value={value}>{label}</option>
              ))}
            </select>
          </label>
        </div>
      )}
    </header>
  );
}
