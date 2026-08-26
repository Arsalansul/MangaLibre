"use client";

import { Header } from "@/components/header";
import { TitleCard } from "@/components/title-card";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useQuery } from "react-query";
import { fetchLibrary } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { LIBRARY_STATUS_LABELS } from "@/types/types";
import Link from "next/link";

const STATUS_VALUES = ["reading", "completed", "on_hold", "dropped", "plan_to_read"];

export default function LibraryPage() {
  const { isAuthenticated, loadFromStorage } = useAuth();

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

  if (!isAuthenticated) {
    return (
      <div className="min-h-screen">
        <Header />
        <main className="max-w-7xl mx-auto px-4 py-6">
          <h1 className="text-2xl font-bold mb-6">📚 Моя библиотека</h1>
          <div className="text-center py-16 text-muted-foreground">
            <p className="text-lg mb-2">Войдите, чтобы увидеть свою библиотеку</p>
            <Link href="/login" className="text-primary text-sm">Войти →</Link>
          </div>
        </main>
      </div>
    );
  }

  const byStatus = (status: string) => library?.filter((e) => e.status === status) ?? [];

  return (
    <div className="min-h-screen">
      <Header />

      <main className="max-w-7xl mx-auto px-4 py-6">
        <h1 className="text-2xl font-bold mb-6">📚 Моя библиотека</h1>

        <Tabs defaultValue="reading">
          <TabsList className="grid w-full grid-cols-5 mb-6">
            {STATUS_VALUES.map((status) => (
              <TabsTrigger key={status} value={status}>
                {LIBRARY_STATUS_LABELS[status]} ({byStatus(status).length})
              </TabsTrigger>
            ))}
          </TabsList>

          {STATUS_VALUES.map((status) => {
            const items = byStatus(status);
            return (
              <TabsContent key={status} value={status}>
                {isLoading ? (
                  <div className="text-center py-16 text-muted-foreground">Загрузка...</div>
                ) : items.length === 0 ? (
                  <div className="text-center py-16 text-muted-foreground">
                    <p className="text-lg mb-2">Пусто</p>
                    <p className="text-sm">Добавьте тайтлы из каталога</p>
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
        </Tabs>
      </main>
    </div>
  );
}