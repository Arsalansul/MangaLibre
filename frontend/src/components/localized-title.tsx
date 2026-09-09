"use client";

import type { Title } from "@/types/types";
import { getLocalizedTitle, useTitleDisplayLanguage } from "@/lib/title-language";

export function LocalizedTitle({ title, className }: { title: Title; className?: string }) {
  const language = useTitleDisplayLanguage();
  return <span className={className}>{getLocalizedTitle(title, language)}</span>;
}
