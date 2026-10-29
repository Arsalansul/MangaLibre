export const SITE_NAME = "MangaLibre";

export const SITE_URL = (
  process.env.NEXT_PUBLIC_SITE_URL ?? "https://mangalibre.com"
).replace(/\/$/, "");

export const LEGAL_EMAIL =
  process.env.NEXT_PUBLIC_LEGAL_EMAIL ?? "legal@mangalibre.com";

export const SELLER_LEGAL_NAME =
  process.env.NEXT_PUBLIC_SELLER_LEGAL_NAME?.trim() ?? "";

export const SELLER_INN = process.env.NEXT_PUBLIC_SELLER_INN?.trim() ?? "";

export const SELLER_REGISTRATION_NUMBER =
  process.env.NEXT_PUBLIC_SELLER_REGISTRATION_NUMBER?.trim() ?? "";

export const SELLER_LOCATION =
  process.env.NEXT_PUBLIC_SELLER_LOCATION?.trim() ?? "";

export const SELLER_PHONE =
  process.env.NEXT_PUBLIC_SELLER_PHONE?.trim() ?? "";

export const HAS_SELLER_DETAILS = Boolean(SELLER_LEGAL_NAME && SELLER_INN);

export const LEGAL_EFFECTIVE_DATE = "10 сентября 2026 года";
export const LEGAL_EFFECTIVE_DATE_EN = "September 10, 2026";
