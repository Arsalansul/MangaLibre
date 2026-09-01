"use client";

import { localize, useUiLocale } from "@/stores/ui-locale";

export function UiText({ ru, en }: { ru: string; en: string }) {
  const locale = useUiLocale((state) => state.locale);
  return <>{localize(locale, ru, en)}</>;
}
