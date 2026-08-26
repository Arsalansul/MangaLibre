"use client";

import { useState } from "react";
import { useRouter } from "next/navigation";
import { Header } from "@/components/header";
import { loginUser, registerUser, fetchMe } from "@/lib/api";
import { useAuth } from "@/lib/auth";

export default function LoginPage() {
  const router = useRouter();
  const { setAuth } = useAuth();
  const [mode, setMode] = useState<"login" | "register">("login");
  const [username, setUsername] = useState("");
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [loading, setLoading] = useState(false);

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setLoading(true);

    try {
      if (mode === "register") {
        await registerUser({ username, email, password });
      }
      const token = await loginUser(username, password);
      const user = await fetchMe();
      setAuth(user, token.access_token);
      router.push("/library");
    } catch (err: unknown) {
      const msg =
        err instanceof Error
          ? err.message
          : typeof err === "object" && err !== null && "response" in err
            ? // @ts-expect-error — axios error shape
              err.response?.data?.detail ?? "Ошибка"
            : "Ошибка";
      setError(msg);
    } finally {
      setLoading(false);
    }
  };

  return (
    <div className="min-h-screen">
      <Header />

      <main className="max-w-md mx-auto px-4 py-12">
        <h1 className="text-2xl font-bold mb-6 text-center">
          {mode === "login" ? "Вход" : "Регистрация"}
        </h1>

        {/* Toggle */}
        <div className="flex gap-2 mb-6">
          <button
            className={`btn flex-1 text-sm ${mode === "login" ? "btn-primary" : ""}`}
            onClick={() => setMode("login")}
          >
            Вход
          </button>
          <button
            className={`btn flex-1 text-sm ${mode === "register" ? "btn-primary" : ""}`}
            onClick={() => setMode("register")}
          >
            Регистрация
          </button>
        </div>

        <form onSubmit={handleSubmit} className="space-y-4">
          <div>
            <label className="text-sm text-muted-foreground block mb-1">Имя пользователя</label>
            <input
              type="text"
              required
              className="input w-full"
              value={username}
              onChange={(e) => setUsername(e.target.value)}
            />
          </div>

          {mode === "register" && (
            <div>
              <label className="text-sm text-muted-foreground block mb-1">Email</label>
              <input
                type="email"
                required
                className="input w-full"
                value={email}
                onChange={(e) => setEmail(e.target.value)}
              />
            </div>
          )}

          <div>
            <label className="text-sm text-muted-foreground block mb-1">Пароль</label>
            <input
              type="password"
              required
              className="input w-full"
              value={password}
              onChange={(e) => setPassword(e.target.value)}
            />
          </div>

          {error && (
            <p className="text-sm text-red-400">{error}</p>
          )}

          <button
            type="submit"
            className="btn btn-primary w-full"
            disabled={loading}
          >
            {loading ? "Загрузка..." : mode === "login" ? "Войти" : "Зарегистрироваться"}
          </button>
        </form>
      </main>
    </div>
  );
}