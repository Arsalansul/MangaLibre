"use client";

import { Header } from "@/components/header";
import { TitleCard } from "@/components/title-card";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useState } from "react";
import { useQuery } from "react-query";
import { fetchFavorites, fetchLibrary } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { LIBRARY_STATUS_LABELS } from "@/types/types";
import Link from "next/link";
import { localize, useUiLocale } from "@/stores/ui-locale";
import { Heart } from "lucide-react";

const STATUS_VALUES = ["reading", "completed", "on_hold", "dropped", "plan_to_read"];
const STATUS_LABELS_EN: Record<string, string> = { reading: "Reading", completed: "Completed", on_hold: "On hold", dropped: "Dropped", plan_to_read: "Plan to read" };

export default function LibraryPage() {
  const { isAuthenticated, loadFromStorage } = useAuth();
  const locale = useUiLocale((state) => state.locale);
  const l = (ru: string, en: string) => localize(locale, ru, en);
  const [favoritesOnly, setFavoritesOnly] = useState(false);

  // Загружаем токен из localStorage при монтировании
  useQuery("auth-check", () => {
    loadFromStorage();
    return null;
  });

  const { data: library, isLoading } = useQuery(
    "library",
    () => fetchLibrary(),
    { enabled: isAuthenticated },
  );
  const { data: favorites, isLoading: favoritesLoading } = useQuery("favorites", fetchFavorites, { enabled: isAuthenticated });

  if (!isAuthenticated) {
    return (
      <div className="min-h-screen">
        <Header />
        <main className="max-w-7xl mx-auto px-4 py-6">
          <h1 className="text-2xl font-bold mb-6">📚 {l("Моя библиотека", "My library")}</h1>
          <div className="text-center py-16 text-muted-foreground">
            <p className="text-lg mb-2">{l("Войдите, чтобы увидеть свою библиотеку", "Sign in to view your library")}</p>
            <Link href="/login?next=%2Flibrary" className="text-primary text-sm">{l("Войти", "Sign in")} →</Link>
          </div>
        </main>
      </div>
    );
  }

  const favoriteIds = new Set((favorites ?? []).map((title) => title.id));
  const byStatus = (status: string) => library?.filter((e) => e.status === status && (!favoritesOnly || favoriteIds.has(e.title_id))) ?? [];

  return (
    <div className="min-h-screen">
      <Header />

      <main className="max-w-7xl mx-auto px-4 py-6">
        <div className="mb-6 flex flex-wrap items-center justify-between gap-3">
          <h1 className="text-2xl font-bold">📚 {l("Моя библиотека", "My library")}</h1>
          <button type="button" className={`btn flex items-center gap-2 text-sm ${favoritesOnly ? "border border-[#8f3a32] bg-[#331c1a] text-[#f2b1a8]" : "btn-secondary"}`} aria-pressed={favoritesOnly} onClick={() => setFavoritesOnly((value) => !value)}>
            <Heart className={`h-4 w-4 ${favoritesOnly ? "fill-current" : ""}`} />{l("Только любимые", "Favorites only")}
          </button>
        </div>

        <Tabs defaultValue="reading">
          <TabsList className="mb-6 grid h-auto w-full grid-cols-2 gap-1 sm:grid-cols-3 lg:grid-cols-6">
            {STATUS_VALUES.map((status) => (
              <TabsTrigger key={status} value={status}>
                {locale === "en" ? STATUS_LABELS_EN[status] : LIBRARY_STATUS_LABELS[status]} ({byStatus(status).length})
              </TabsTrigger>
            ))}
            <TabsTrigger value="favorites" className="gap-1.5"><Heart className="h-3.5 w-3.5" />{l("Любимое", "Favorites")} ({favorites?.length ?? 0})</TabsTrigger>
          </TabsList>

          {STATUS_VALUES.map((status) => {
            const items = byStatus(status);
            return (
              <TabsContent key={status} value={status}>
                {isLoading ? (
                  <div className="text-center py-16 text-muted-foreground">{l("Загрузка...", "Loading...")}</div>
                ) : items.length === 0 ? (
                  <div className="text-center py-16 text-muted-foreground">
                    <p className="text-lg mb-2">{l("Пусто", "Empty")}</p>
                    <p className="text-sm">{l("Добавьте тайтлы из каталога", "Add titles from the catalog")}</p>
                  </div>
                ) : (
                  <div className="grid grid-cols-2 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 xl:grid-cols-6 gap-4">
                    {items.map((entry) => (
                      <TitleCard key={entry.id} title={entry.title} />
                    ))}
                  </div>
                )}
              </TabsContent>
            );
          })}
          <TabsContent value="favorites">
            {favoritesLoading ? (
              <div className="py-16 text-center text-muted-foreground">{l("Загрузка...", "Loading...")}</div>
            ) : !favorites?.length ? (
              <div className="py-16 text-center text-muted-foreground"><Heart className="mx-auto mb-3 h-7 w-7" /><p className="mb-2 text-lg">{l("Любимых тайтлов пока нет", "No favorites yet")}</p><p className="text-sm">{l("Нажмите на сердце на странице тайтла", "Tap the heart on a title page")}</p></div>
            ) : (
              <div className="grid grid-cols-2 gap-4 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 xl:grid-cols-6">{favorites.map((title) => <TitleCard key={title.id} title={title} />)}</div>
            )}
          </TabsContent>
        </Tabs>
      </main>
    </div>
  );
}
