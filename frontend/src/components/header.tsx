"use client";

import Link from "next/link";
import { usePathname, useRouter } from "next/navigation";
import { useState, useEffect } from "react";
import { useQuery } from "react-query";
import * as DropdownMenu from "@radix-ui/react-dropdown-menu";
import { Menu, Search, User, BookOpen, LogOut, Database, Users, UserRoundCheck, Gem, Bell } from "lucide-react";
import { useAuth } from "@/lib/auth";
import { fetchFriendSummary, fetchNotifications, fetchWallet } from "@/lib/api";
import { SearchAutocomplete } from "@/components/search-autocomplete";
import { FramedAvatar } from "@/components/framed-avatar";
import { localize, UI_LOCALE_LABELS, useTranslations, useUiLocale, type UiLocale } from "@/stores/ui-locale";

// Listed twice below -- as a dropdown from sm up, as flat rows in the burger
// under it -- so the two copies cannot drift apart.
const ADMIN_LINKS = [
  { href: "/admin/collections", label: "Импорт коллекций" },
  { href: "/admin/sources", label: "Источники глав" },
  { href: "/admin/ambiguous", label: "Спорные тайтлы MWX" },
  { href: "/admin/moderation", label: "Карантин контента" },
  { href: "/admin/teams", label: "Команды переводчиков" },
  { href: "/admin/wallet", label: "Операции Либр" },
  { href: "/admin/libra-packages", label: "Пакеты Либр" },
  { href: "/admin/avatar-frames", label: "Каталог рамок" },
];

function libraAmount(value: number, locale: UiLocale) {
  if (locale === "en") return `${value} Libra`;
  const mod100 = value % 100;
  const mod10 = value % 10;
  const noun = mod100 >= 11 && mod100 <= 14 ? "либр" : mod10 === 1 ? "либра" : mod10 >= 2 && mod10 <= 4 ? "либры" : "либр";
  return `${value} ${noun}`;
}

export function Header() {
  const router = useRouter();
  const pathname = usePathname();
  const { isAuthenticated, user, logout } = useAuth();
  const { locale, t } = useTranslations();
  const { setLocale, load: loadUiLocale } = useUiLocale();
  const [query, setQuery] = useState("");
  const [mobileOpen, setMobileOpen] = useState(false);
  // Only below sm, where the inline form above is hidden. It and the burger
  // are the same kind of row under the same sticky header, so they take
  // turns rather than stacking into 200px of chrome.
  const [searchOpen, setSearchOpen] = useState(false);
  // Membership, not a flag on the user, is what makes someone a team user, so
  // the entry point simply follows the list `/api/users/me` returns.
  const teams = user?.teams ?? [];
  const teamsLabel = t(teams.length > 1 ? "teams" : "team");
  const friendSummary = useQuery("friend-summary", fetchFriendSummary, {
    enabled: isAuthenticated,
    retry: false,
    refetchInterval: 30_000,
    refetchIntervalInBackground: false,
  });
  const incomingRequests = friendSummary.data?.incoming_count ?? 0;
  const wallet = useQuery(["libra-wallet"], fetchWallet, {
    enabled: isAuthenticated,
    retry: false,
    staleTime: 30_000,
  });
  const notifications = useQuery(["notifications"], fetchNotifications, {
    enabled: isAuthenticated,
    retry: false,
    staleTime: 30_000,
    refetchInterval: 60_000,
    refetchIntervalInBackground: false,
  });
  const unreadNotifications = notifications.data?.unread_count ?? 0;
  const notificationCount = unreadNotifications > 99 ? "99+" : String(unreadNotifications);
  const requestCount = incomingRequests > 9 ? "9+" : String(incomingRequests);
  const friendsLabel = incomingRequests
    ? localize(locale, `Друзья, входящих заявок: ${incomingRequests}`, `Friends, incoming requests: ${incomingRequests}`)
    : localize(locale, "Друзья", "Friends");

  // The session itself is hydrated app-wide by AuthBoot; the header only has
  // the interface language to pick up.
  useEffect(() => {
    loadUiLocale();
  }, [loadUiLocale]);

  useEffect(() => {
    const currentQuery = new URLSearchParams(window.location.search).get("q") ?? "";
    setQuery(pathname === "/search" ? currentQuery : "");
    setSearchOpen(false);
    setMobileOpen(false);
  }, [pathname]);

  // Every way out of the field closes the phone row behind it -- landing on
  // the results with the search bar still covering them is the one thing a
  // reader never wants. Closing a row that was never open is a no-op, so
  // the desktop form shares these.
  const goToSearch = (value: string) => {
    const trimmed = value.trim();
    if (!trimmed) return;
    setSearchOpen(false);
    router.push(`/search?q=${encodeURIComponent(trimmed)}`);
  };

  const goToTitle = (id: number) => {
    setSearchOpen(false);
    router.push(`/title/${id}`);
  };

  const goToAdvancedSearch = (value: string) => {
    setSearchOpen(false);
    router.push(`/search?q=${encodeURIComponent(value)}&external=1`);
  };

  const handleSearch = (e: React.FormEvent) => {
    e.preventDefault();
    goToSearch(query);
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
            <Link href="/library" className="nav-link">
              {t("library")}
            </Link>
            <Link href="/collections" className="nav-link">{localize(locale, "Коллекции", "Collections")}</Link>
          </nav>
        </div>

        {/* Search */}
        <form className="mx-auto hidden w-full max-w-md flex-1 sm:block" onSubmit={handleSearch}>
          <SearchAutocomplete
            value={query}
            onChange={setQuery}
            onSubmit={goToSearch}
            onSelect={(title) => goToTitle(title.id)}
            onAdvancedSearch={goToAdvancedSearch}
            inputClassName="input w-full pl-9 pr-3 py-2 text-sm"
          />
        </form>

        {/* Actions */}
        <div className="flex shrink-0 items-center gap-2 sm:gap-3">
          {/* Below sm the form above is hidden, and this is the only way into a
              catalogue of a hundred thousand titles. It opens a row under the
              header instead of widening this cluster: at 375px the bar is the
              brand mark plus three or four of these already, and the field
              itself needs the full width to be worth typing into. */}
          <button
            type="button"
            className="header-action sm:hidden"
            onClick={() => { setMobileOpen(false); setSearchOpen((open) => !open); }}
            aria-expanded={searchOpen}
            aria-controls="mobile-search"
            aria-label={searchOpen ? t("closeSearch") : t("openSearch")}
          >
            <Search className="w-5 h-5" />
          </button>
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
          <Link
            href="/profile/libra"
            className="header-action hidden sm:flex"
            aria-label={isAuthenticated
              ? localize(
                  locale,
                  wallet.data ? `Баланс: ${libraAmount(wallet.data.balance, locale)}. Открыть магазин Либр` : "Либры. Открыть магазин",
                  wallet.data ? `Balance: ${wallet.data.balance} Libra. Open Libra store` : "Libra. Open store",
                )
              : localize(locale, "Либры. Открыть магазин", "Libra. Open store")}
          >
            <Gem className="h-4 w-4" />
            <span className="tabular-nums">
              {isAuthenticated && wallet.data
                ? libraAmount(wallet.data.balance, locale)
                : isAuthenticated && wallet.isLoading
                  ? "…"
                  : localize(locale, "Либры", "Libra")}
            </span>
          </Link>
          {isAuthenticated ? (
            <>
              <Link
                href="/notifications"
                className="header-action"
                aria-label={localize(
                  locale,
                  unreadNotifications ? `Уведомления, непрочитанных: ${unreadNotifications}` : "Уведомления",
                  unreadNotifications ? `Notifications, unread: ${unreadNotifications}` : "Notifications",
                )}
              >
                <Bell className="h-5 w-5" />
                {unreadNotifications > 0 && <span className="friend-request-count" aria-hidden="true">{notificationCount}</span>}
              </Link>
              {user?.is_admin && (
                <DropdownMenu.Root>
                  <DropdownMenu.Trigger className="header-action hidden sm:flex" aria-label="Администрирование">
                    <Database className="w-4 h-4" />
                    <span className="hidden 2xl:inline">Админка</span>
                  </DropdownMenu.Trigger>
                  <DropdownMenu.Portal>
                    <DropdownMenu.Content
                      align="end"
                      sideOffset={6}
                      className="z-50 min-w-[13rem] border border-border bg-card py-1"
                      style={{ borderRadius: 2 }}
                    >
                      {ADMIN_LINKS.map((item) => (
                        <DropdownMenu.Item key={item.href} asChild>
                          <Link
                            href={item.href}
                            className="flex min-h-11 cursor-pointer items-center px-[14px] text-sm text-foreground outline-none data-[highlighted]:bg-muted"
                          >
                            {item.label}
                          </Link>
                        </DropdownMenu.Item>
                      ))}
                    </DropdownMenu.Content>
                  </DropdownMenu.Portal>
                </DropdownMenu.Root>
              )}
              {teams.length === 1 && (
                <Link
                  href={`/team/${teams[0].slug}/uploads`}
                  className="header-action hidden sm:flex"
                  aria-label={teamsLabel}
                >
                  <Users className="w-4 h-4" />
                  <span className="hidden 2xl:inline">{teamsLabel}</span>
                </Link>
              )}
              {teams.length > 1 && (
                <DropdownMenu.Root>
                  <DropdownMenu.Trigger className="header-action hidden sm:flex" aria-label={t("teamsMenu")}>
                    <Users className="w-4 h-4" />
                    <span className="hidden 2xl:inline">{teamsLabel}</span>
                  </DropdownMenu.Trigger>
                  <DropdownMenu.Portal>
                    <DropdownMenu.Content
                      align="end"
                      sideOffset={6}
                      className="z-50 min-w-[13rem] border border-border bg-card py-1"
                      style={{ borderRadius: 2 }}
                    >
                      {teams.map((team) => (
                        <DropdownMenu.Item key={team.slug} asChild>
                          <Link
                            href={`/team/${team.slug}/uploads`}
                            className="flex min-h-11 cursor-pointer items-center px-[14px] text-sm text-foreground outline-none data-[highlighted]:bg-muted"
                          >
                            {team.name}
                          </Link>
                        </DropdownMenu.Item>
                      ))}
                    </DropdownMenu.Content>
                  </DropdownMenu.Portal>
                </DropdownMenu.Root>
              )}
              <Link
                href="/profile"
                className="header-action"
                aria-label={user
                  ? localize(locale, `Профиль пользователя ${user.username}`, `${user.username}'s profile`)
                  : t("profile")}
              >
                {user ? (
                  <FramedAvatar className="header-avatar" src={user.avatar} fallback={user.username.slice(0, 1).toUpperCase()} frame={user.active_avatar_frame} compact />
                ) : (
                  <User className="w-4 h-4" />
                )}
                <span className="hidden sm:inline">{user?.username ?? t("profile")}</span>
              </Link>
              <Link href="/friends" className="header-action hidden sm:flex" aria-label={friendsLabel}>
                <UserRoundCheck className="h-4 w-4" />
                <span className="hidden 2xl:inline">{localize(locale, "Друзья", "Friends")}</span>
                {incomingRequests > 0 && <span className="friend-request-count" aria-hidden="true">{requestCount}</span>}
              </Link>
              {/* From sm up only. Below that it followed teams and admin into
                 the burger: the bar has room for three 44px targets and it
                 spends them on search, profile and the panel itself. It also
                 stops being a 32px button flush against "Profile", the one
                 pair on the page where a mis-tap costs the reader a session. */}
              <button onClick={handleLogout} className="header-action hidden sm:flex" aria-label={t("logout")}>
                <LogOut className="w-4 h-4" />
                <span>{t("logout")}</span>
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
            onClick={() => { setSearchOpen(false); setMobileOpen((open) => !open); }}
            aria-expanded={mobileOpen}
            aria-controls="mobile-navigation"
            aria-label={incomingRequests > 0
              ? `${mobileOpen ? t("closeMenu") : t("openMenu")}. ${friendsLabel}`
              : mobileOpen ? t("closeMenu") : t("openMenu")}
          >
            <Menu className="w-5 h-5" />
            {incomingRequests > 0 && <span className="friend-request-count" aria-hidden="true">{requestCount}</span>}
          </button>
        </div>
      </div>
      {/* A row inside the sticky header, the same shape as the burger panel
          under it, so the autocomplete's `absolute top-full` list drops
          straight from the field and over the page. The 16px type is not a
          style choice: below that, iOS Safari zooms the whole document the
          moment the field takes focus, and the header is left half off the
          screen. Nothing closes the row on blur -- a stray tap must not throw
          away a half-typed query, and the list already closes on its own. */}
      {searchOpen && (
        <div id="mobile-search" className="border-t border-border bg-[#0c120f] px-4 py-2 sm:hidden">
          <form onSubmit={handleSearch}>
            <SearchAutocomplete
              autoFocus
              value={query}
              onChange={setQuery}
              onSubmit={goToSearch}
              onSelect={(title) => goToTitle(title.id)}
              onAdvancedSearch={goToAdvancedSearch}
              inputClassName="input h-11 w-full pl-9 pr-3 text-base"
            />
          </form>
        </div>
      )}
      {mobileOpen && (
        <div id="mobile-navigation" className="mobile-navigation lg:hidden">
          <nav aria-label={t("mobileNavigation")}>
            <Link href="/catalog" onClick={() => setMobileOpen(false)}>{t("catalog")}</Link>
            <Link href="/library" onClick={() => setMobileOpen(false)}><BookOpen className="h-4 w-4" />{t("library")}</Link>
            <Link href="/collections" onClick={() => setMobileOpen(false)}>{localize(locale, "Коллекции", "Collections")}</Link>
            <Link className="min-h-11" href="/profile/libra" onClick={() => setMobileOpen(false)}><Gem className="h-4 w-4" />{localize(locale, "Либры", "Libra")}{isAuthenticated && <span className="ml-auto tabular-nums">{wallet.data ? libraAmount(wallet.data.balance, locale) : "—"}</span>}</Link>
            {isAuthenticated && <Link href="/friends" onClick={() => setMobileOpen(false)} aria-label={friendsLabel}><UserRoundCheck className="h-4 w-4" />{localize(locale, "Друзья", "Friends")}{incomingRequests > 0 && <span className="friend-request-count" aria-hidden="true">{requestCount}</span>}</Link>}
            {isAuthenticated && <Link href="/notifications" onClick={() => setMobileOpen(false)}><Bell className="h-4 w-4" />{localize(locale, "Уведомления", "Notifications")}{unreadNotifications > 0 && <span className="friend-request-count" aria-hidden="true">{notificationCount}</span>}</Link>}
            {/* Below sm the action cluster is already four icons wide, so the
                team entry lives here instead — flat rows, since a nested menu
                inside the burger cannot be hit with a thumb. */}
            {teams.length > 0 && (
              <div className="grid gap-1 sm:hidden">
                {teams.length > 1 && (
                  <p className="px-2 pt-2 text-xs uppercase tracking-[0.08em] text-muted-foreground">{t("teams")}</p>
                )}
                {teams.map((team) => (
                  <Link key={team.slug} href={`/team/${team.slug}/uploads`} onClick={() => setMobileOpen(false)}>
                    <Users className="h-4 w-4" />{team.name}
                  </Link>
                ))}
              </div>
            )}
            {/* And the admin entry follows it down here for the same reason,
                now that the phone bar has spent a slot on search. */}
            {user?.is_admin && (
              <div className="grid gap-1 sm:hidden">
                <p className="px-2 pt-2 text-xs uppercase tracking-[0.08em] text-muted-foreground">Админка</p>
                {ADMIN_LINKS.map((item) => (
                  <Link key={item.href} href={item.href} onClick={() => setMobileOpen(false)}>
                    <Database className="h-4 w-4" />{item.label}
                  </Link>
                ))}
              </div>
            )}
          </nav>
          <label className="language-select flex xl:hidden">
            <span>{t("language")}</span>
            <select value={locale} onChange={(event) => setLocale(event.target.value as UiLocale)} aria-label={t("language")}>
              {Object.entries(UI_LOCALE_LABELS).map(([value, label]) => (
                <option key={value} value={value}>{label}</option>
              ))}
            </select>
          </label>
          {/* Last, under a rule, because it is the one row here that ends a
              session rather than opening a page. `handleLogout` pushes to /,
              which closes nothing when the reader is already there. */}
          {isAuthenticated && (
            <button
              type="button"
              onClick={() => { setMobileOpen(false); handleLogout(); }}
              className="mt-3 flex min-h-11 w-full items-center gap-2 border-t border-border px-2 pt-3 text-sm text-foreground sm:hidden"
            >
              <LogOut className="h-4 w-4" />{t("logout")}
            </button>
          )}
        </div>
      )}
    </header>
  );
}
