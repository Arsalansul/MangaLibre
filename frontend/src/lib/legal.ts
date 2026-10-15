export const SITE_NAME = "MangaLibre";

export const SITE_URL = (
  process.env.NEXT_PUBLIC_SITE_URL ?? "https://mangalibre.com"
).replace(/\/$/, "");

export const LEGAL_EMAIL =
  process.env.NEXT_PUBLIC_LEGAL_EMAIL ?? "legal@mangalibre.com";

export const LEGAL_EFFECTIVE_DATE = "10 сентября 2026 года";
export const LEGAL_EFFECTIVE_DATE_EN = "September 10, 2026";
