"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useState, useEffect } from "react";
import { Menu, User, BookOpen, LogOut } from "lucide-react";
import { useAuth } from "@/lib/auth";
import { SearchAutocomplete } from "@/components/search-autocomplete";

export function Header() {
  const router = useRouter();
  const pathname = usePathname();
  const { isAuthenticated, user, logout, loadFromStorage } = useAuth();
  const [query, setQuery] = useState("");

  useEffect(() => {
    loadFromStorage();
  }, [loadFromStorage]);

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
    <header className="border-b border-border bg-sidebar/80 backdrop-blur-sm sticky top-0 z-50">
      <div className="max-w-7xl mx-auto px-4 h-14 flex items-center justify-between">
        {/* Logo */}
        <div className="flex items-center gap-6">
          <Link href="/" className="flex items-center gap-2">
            <span className="text-xl font-bold text-primary">WebManga</span>
          </Link>

          <nav className="hidden md:flex items-center gap-4 text-sm">
            <Link href="/catalog" className="hover:text-primary transition-colors">
              Каталог
            </Link>
            <Link href="/catalog?sort=rating" className="hover:text-primary transition-colors">
              Популярное
            </Link>
            <Link href="/catalog?sort=created_at" className="hover:text-primary transition-colors">
              Новинки
            </Link>
          </nav>
        </div>

        {/* Search */}
        <form className="flex-1 max-w-md mx-4 hidden sm:block" onSubmit={handleSearch}>
          <SearchAutocomplete
            value={query}
            onChange={setQuery}
            onSubmit={(value) => router.push(`/search?q=${encodeURIComponent(value)}`)}
            onSelect={(title) => router.push(`/title/${title.id}`)}
            inputClassName="input w-full pl-9 pr-3 py-1.5 text-sm"
          />
        </form>

        {/* Actions */}
        <div className="flex items-center gap-3">
          <Link href="/library" className="flex items-center gap-1 text-sm hover:text-primary transition-colors">
            <BookOpen className="w-4 h-4" />
            <span className="hidden sm:inline">Библиотека</span>
          </Link>
          {isAuthenticated ? (
            <>
              <Link href="/profile" className="flex items-center gap-1 text-sm hover:text-primary transition-colors">
                <User className="w-4 h-4" />
                <span className="hidden sm:inline">{user?.username ?? "Профиль"}</span>
              </Link>
              <button onClick={handleLogout} className="flex items-center gap-1 text-sm hover:text-primary transition-colors">
                <LogOut className="w-4 h-4" />
                <span className="hidden sm:inline">Выйти</span>
              </button>
            </>
          ) : (
            <Link href="/login" className="flex items-center gap-1 text-sm hover:text-primary transition-colors">
              <User className="w-4 h-4" />
              <span className="hidden sm:inline">Войти</span>
            </Link>
          )}
          <button className="md:hidden p-1">
            <Menu className="w-5 h-5" />
          </button>
        </div>
      </div>
    </header>
  );
}
