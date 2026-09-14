"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { useTransition } from "react";
import { localize, useUiLocale } from "@/stores/ui-locale";
import { displayName } from "@/components/vocabulary-select";
import type { VocabularyEntry } from "@/types/types";

interface CatalogEmptyProps {
  genres: VocabularyEntry[];
  /** Included labels only: dropping an exclusion cannot widen an empty AND. */
  selected: { key: "genre" | "tag"; slug: string }[];
  match: string;
}

/**
 * What the reader sees when the filter they built matches nothing.
 *
 * The median title carries four genres, so an AND of five is almost always
 * empty -- and the reader has no way of knowing which of the five did it.
 * Usually it is the rarest: the vocabulary runs from thirty-seven thousand
 * titles down to eleven, so one narrow pick sinks an otherwise broad filter.
 * Naming that one and offering to drop it beats asking them to guess.
 */
export function CatalogEmpty({ genres, selected, match }: CatalogEmptyProps) {
  const router = useRouter();
  const searchParams = useSearchParams();
  const locale = useUiLocale((state) => state.locale);
  const l = (ru: string, en: string) => localize(locale, ru, en);
  const [isPending, startTransition] = useTransition();

  const bySlug = new Map(genres.map((entry) => [entry.slug, entry]));
  const rarest = selected
    .map((item) => ({ ...item, entry: bySlug.get(item.slug) }))
    .filter((item) => item.entry)
    .sort((a, b) => a.entry!.count - b.entry!.count)[0];
  // Under "any" a title needs one of the selected labels, so no single label
  // is responsible for the emptiness and dropping one cannot help.
  const offerDrop = match !== "any" && selected.length > 1 && Boolean(rarest);

  const drop = () => {
    if (!rarest) return;
    const params = new URLSearchParams(searchParams.toString());
    const kept = params.getAll(rarest.key).filter((value) => value !== rarest.slug);
    params.delete(rarest.key);
    kept.forEach((value) => params.append(rarest.key, value));
    params.delete("page");
    startTransition(() => router.push(`/catalog?${params.toString()}`));
  };

  return (
    <div className="border border-[#d2c3a8]/20 px-6 py-20 text-center">
      <p className="font-serif text-xl text-[#ddd3c2]">{l("Тайтлы не найдены", "No titles found")}</p>
      <p className="mt-2 text-sm text-[#a49b8e]">
        {selected.length > 1 && match !== "any"
          ? l(
              "Ни один тайтл не отмечен всеми выбранными метками сразу.",
              "No title carries every selected label at once.",
            )
          : l("Сбросьте часть фильтров и попробуйте снова.", "Clear some filters and try again.")}
      </p>
      {offerDrop && (
        <button
          type="button"
          onClick={drop}
          disabled={isPending}
          className="mt-5 h-10 border border-[#a33734]/70 px-5 text-sm text-[#ddd3c2] transition-colors hover:bg-[#a33734]/10 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[#d78a80] disabled:cursor-wait disabled:opacity-60"
        >
          {l(
            `Убрать самую редкую метку — «${displayName(rarest!.entry!, locale)}»`,
            `Drop the rarest label — “${displayName(rarest!.entry!, locale)}”`,
          )}
        </button>
      )}
    </div>
  );
}
