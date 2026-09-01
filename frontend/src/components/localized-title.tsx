"use client";

import type { Title } from "@/types/types";
import { getLocalizedTitle, useTitleLanguage } from "@/lib/title-language";

export function LocalizedTitle({ title, className }: { title: Title; className?: string }) {
  const language = useTitleLanguage((state) => state.language);
  return <span className={className}>{getLocalizedTitle(title, language)}</span>;
}
