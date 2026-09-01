"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useState, useEffect } from "react";
import { Menu, User, BookOpen, LogOut } from "lucide-react";
import { useAuth } from "@/lib/auth";
import { SearchAutocomplete } from "@/components/search-autocomplete";
import {
  TITLE_LANGUAGE_LABELS,
  useTitleLanguage,
  type TitleLanguage,
} from "@/lib/title-language";

export function Header() {
  const router = useRouter();
  const pathname = usePathname();
  const { isAuthenticated, user, logout, loadFromStorage } = useAuth();
  const { language, setLanguage, load: loadTitleLanguage } = useTitleLanguage();
  const [query, setQuery] = useState("");
  const [mobileOpen, setMobileOpen] = useState(false);

  useEffect(() => {
    loadFromStorage();
    loadTitleLanguage();
  }, [loadFromStorage, loadTitleLanguage]);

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
          <Link href="/" className="brand-mark" aria-label="WebManga — главная">
            Web<span>Manga</span>
          </Link>

          <nav className="hidden items-center gap-6 text-sm lg:flex" aria-label="Основная навигация">
            <Link href="/catalog" className="nav-link">
              Каталог
            </Link>
            <Link href="/catalog?sort=rating" className="nav-link">
              Популярное
            </Link>
            <Link href="/library" className="nav-link">
              Моя библиотека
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
            <span>Язык тайтлов</span>
            <select
              value={language}
              onChange={(event) => setLanguage(event.target.value as TitleLanguage)}
              aria-label="Язык названий тайтлов"
            >
              {Object.entries(TITLE_LANGUAGE_LABELS).map(([value, label]) => (
                <option key={value} value={value}>{label}</option>
              ))}
            </select>
          </label>
          {isAuthenticated ? (
            <>
              <Link href="/profile" className="header-action">
                <User className="w-4 h-4" />
                <span className="hidden sm:inline">{user?.username ?? "Профиль"}</span>
              </Link>
              <button onClick={handleLogout} className="header-action" aria-label="Выйти">
                <LogOut className="w-4 h-4" />
                <span className="hidden sm:inline">Выйти</span>
              </button>
            </>
          ) : (
            <Link href="/login" className="header-action">
              <User className="w-4 h-4" />
              <span className="hidden sm:inline">Войти</span>
            </Link>
          )}
          <button
            className="header-action lg:hidden"
            onClick={() => setMobileOpen((open) => !open)}
            aria-expanded={mobileOpen}
            aria-controls="mobile-navigation"
            aria-label={mobileOpen ? "Закрыть меню" : "Открыть меню"}
          >
            <Menu className="w-5 h-5" />
          </button>
        </div>
      </div>
      {mobileOpen && (
        <div id="mobile-navigation" className="mobile-navigation lg:hidden">
          <nav aria-label="Мобильная навигация">
            <Link href="/catalog" onClick={() => setMobileOpen(false)}>Каталог</Link>
            <Link href="/library" onClick={() => setMobileOpen(false)}><BookOpen className="h-4 w-4" />Моя библиотека</Link>
          </nav>
          <label className="language-select flex xl:hidden">
            <span>Язык тайтлов</span>
            <select value={language} onChange={(event) => setLanguage(event.target.value as TitleLanguage)}>
              {Object.entries(TITLE_LANGUAGE_LABELS).map(([value, label]) => (
                <option key={value} value={value}>{label}</option>
              ))}
            </select>
          </label>
        </div>
      )}
    </header>
  );
}
