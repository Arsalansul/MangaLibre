"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";
import { Header } from "@/components/header";
import { useAuth } from "@/lib/auth";
import { useQuery } from "react-query";
import { fetchMe } from "@/lib/api";
import { localize, useUiLocale } from "@/stores/ui-locale";

export default function ProfilePage() {
  const router = useRouter();
  const { isAuthenticated, user, loadFromStorage, logout } = useAuth();
  const locale = useUiLocale((state) => state.locale);
  const l = (ru: string, en: string) => localize(locale, ru, en);

  useEffect(() => {
    loadFromStorage();
  }, [loadFromStorage]);

  const { data: me } = useQuery("me", () => fetchMe(), {
    enabled: isAuthenticated,
  });

  const displayUser = me ?? user;

  if (!isAuthenticated) {
    return (
      <div className="min-h-screen">
        <Header />
        <main className="max-w-md mx-auto px-4 py-12 text-center text-muted-foreground">
          <p className="mb-2">{l("Войдите, чтобы увидеть профиль", "Sign in to view your profile")}</p>
          <a href="/login?next=%2Fprofile" className="text-primary text-sm">{l("Войти", "Sign in")} →</a>
        </main>
      </div>
    );
  }

  return (
    <div className="min-h-screen">
      <Header />
      <main className="max-w-2xl mx-auto px-4 py-6">
        <h1 className="text-2xl font-bold mb-6">{l("Профиль", "Profile")}</h1>

        <div className="card p-6">
          <div className="flex items-center gap-4 mb-6">
            <div className="w-16 h-16 rounded-full bg-primary/20 flex items-center justify-center text-2xl font-bold text-primary">
              {displayUser?.username?.[0]?.toUpperCase() ?? "?"}
            </div>
            <div>
              <h2 className="text-xl font-bold">{displayUser?.username}</h2>
              <p className="text-sm text-muted-foreground">{displayUser?.email}</p>
            </div>
          </div>

          <div className="grid grid-cols-2 gap-4 text-sm">
            <div>
              <span className="text-muted-foreground">{l("Рейтинг:", "Rating:")}</span>{" "}
              <span className="font-medium">{displayUser?.rating ?? 0}</span>
            </div>
            <div>
              <span className="text-muted-foreground">{l("Статус:", "Status:")}</span>{" "}
              <span className="font-medium">{displayUser?.is_active ? l("Активен", "Active") : l("Деактивирован", "Deactivated")}</span>
            </div>
          </div>

          <button
            className="btn btn-secondary mt-6"
            onClick={() => {
              logout();
              router.push("/");
            }}
          >
            {l("Выйти", "Sign out")}
          </button>
        </div>
      </main>
    </div>
  );
}
