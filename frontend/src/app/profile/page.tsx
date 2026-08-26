"use client";

import { useEffect } from "react";
import { useRouter } from "next/navigation";
import { Header } from "@/components/header";
import { useAuth } from "@/lib/auth";
import { useQuery } from "react-query";
import { fetchMe } from "@/lib/api";

export default function ProfilePage() {
  const router = useRouter();
  const { isAuthenticated, user, loadFromStorage, logout } = useAuth();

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
          <p className="mb-2">Войдите, чтобы увидеть профиль</p>
          <a href="/login" className="text-primary text-sm">Войти →</a>
        </main>
      </div>
    );
  }

  return (
    <div className="min-h-screen">
      <Header />
      <main className="max-w-2xl mx-auto px-4 py-6">
        <h1 className="text-2xl font-bold mb-6">Профиль</h1>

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
              <span className="text-muted-foreground">Рейтинг:</span>{" "}
              <span className="font-medium">{displayUser?.rating ?? 0}</span>
            </div>
            <div>
              <span className="text-muted-foreground">Статус:</span>{" "}
              <span className="font-medium">{displayUser?.is_active ? "Активен" : "Деактивирован"}</span>
            </div>
          </div>

          <button
            className="btn btn-secondary mt-6"
            onClick={() => {
              logout();
              router.push("/");
            }}
          >
            Выйти
          </button>
        </div>
      </main>
    </div>
  );
}