export type SupportProvider = "yoomoney" | "boosty";

export interface SupportConfig {
  provider: SupportProvider;
  url: string;
  providerLabel: string;
}

const provider = process.env.NEXT_PUBLIC_SUPPORT_PROVIDER?.trim().toLowerCase();
const yoomoneyUrl = process.env.NEXT_PUBLIC_YOOMONEY_URL?.trim();
const boostyUrl = process.env.NEXT_PUBLIC_BOOSTY_URL?.trim();

function safeExternalUrl(value: string | undefined, expectedHost: RegExp): string | null {
  if (!value) return null;

  try {
    const parsed = new URL(value);
    if (parsed.protocol !== "https:" || !expectedHost.test(parsed.hostname)) return null;
    return parsed.toString();
  } catch {
    return null;
  }
}

export function getSupportConfig(): SupportConfig | null {
  if (provider === "yoomoney") {
    const url = safeExternalUrl(yoomoneyUrl, /(^|\.)yoomoney\.ru$/i);
    return url ? { provider, url, providerLabel: "ЮMoney" } : null;
  }

  if (provider === "boosty") {
    const url = safeExternalUrl(boostyUrl, /(^|\.)boosty\.to$/i);
    return url ? { provider, url, providerLabel: "Boosty" } : null;
  }

  return null;
}
