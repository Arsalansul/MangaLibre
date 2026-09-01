"use client";

import { useUiLocale } from "@/stores/ui-locale";

export function UiDate({ value }: { value: string }) {
  const locale = useUiLocale((state) => state.locale);
  return <>{new Date(value).toLocaleDateString(locale === "en" ? "en-US" : "ru-RU")}</>;
}
