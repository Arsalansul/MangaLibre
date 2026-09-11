export const SITE_NAME = "MangaLibre";

export const SITE_URL = (
  process.env.NEXT_PUBLIC_SITE_URL ?? "https://mangalibre.ru"
).replace(/\/$/, "");

export const LEGAL_EMAIL =
  process.env.NEXT_PUBLIC_LEGAL_EMAIL ?? "legal@mangalibre.ru";

export const LEGAL_EFFECTIVE_DATE = "10 сентября 2026 года";
