"use client";

import { useRouter, useSearchParams } from "next/navigation";

interface CatalogFiltersProps {
  sort: string;
  type: string;
  status: string;
}

export function CatalogFilters({ sort, type, status }: CatalogFiltersProps) {
  const router = useRouter();
  const params = useSearchParams();

  const navigate = (updates: Record<string, string | undefined>) => {
    const p = new URLSearchParams(params.toString());
    Object.entries(updates).forEach(([k, v]) => {
      if (v) p.set(k, v);
      else p.delete(k);
    });
    // Сброс страницы при смене фильтра
    if (!("page" in updates)) p.delete("page");
    router.push(`/catalog?${p.toString()}`);
  };

  return (
    <div className="flex flex-wrap gap-3 mb-8">
      <select
        className="input text-sm"
        value={sort}
        onChange={(e) => navigate({ sort: e.target.value })}
      >
        <option value="rating">По рейтингу</option>
        <option value="created_at">По дате добавления</option>
        <option value="title">По названию</option>
        <option value="year">По году</option>
      </select>
      <select
        className="input text-sm"
        value={type}
        onChange={(e) => navigate({ type: e.target.value })}
      >
        <option value="">Все типы</option>
        <option value="manga">Манга</option>
        <option value="manhwa">Манхва</option>
        <option value="manhua">Маньхуа</option>
      </select>
      <select
        className="input text-sm"
        value={status}
        onChange={(e) => navigate({ status: e.target.value })}
      >
        <option value="">Любой статус</option>
        <option value="ongoing">Продолжается</option>
        <option value="completed">Завершена</option>
        <option value="hiatus">Пауза</option>
        <option value="cancelled">Отменена</option>
      </select>
    </div>
  );
}
