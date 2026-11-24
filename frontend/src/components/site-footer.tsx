"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { Send } from "lucide-react";
import {
  HAS_SELLER_DETAILS,
  LEGAL_EMAIL,
  SELLER_INN,
  SELLER_LEGAL_NAME,
  SELLER_LOCATION,
  SELLER_PHONE,
  SELLER_REGISTRATION_NUMBER,
  SITE_NAME,
} from "@/lib/legal";
import { localize, useTranslations } from "@/stores/ui-locale";

const telegramUrl = process.env.NEXT_PUBLIC_TELEGRAM_URL?.trim();

const legalLinks = [
  { href: "/copyright", ru: "Правообладателям", en: "Copyright Owners" },
  { href: "/dmca", ru: "DMCA", en: "DMCA" },
  { href: "/terms", ru: "Пользовательское соглашение", en: "Terms of Service" },
  { href: "/payment-terms", ru: "Публичная оферта", en: "Public offer" },
  { href: "/privacy", ru: "Политика конфиденциальности", en: "Privacy Policy" },
];

export function SiteFooter() {
  const pathname = usePathname();
  const { locale, t } = useTranslations();
  const l = (ru: string, en: string) => localize(locale, ru, en);

  // The reader owns the full viewport and has its own fixed navigation bar.
  if (pathname.startsWith("/read/")) return null;

  return (
    <footer className="site-footer">
      <div className="site-footer__inner">
        <div>
          <Link href="/" className="brand-mark" aria-label={l(`${SITE_NAME} — главная`, `${SITE_NAME} — home`)}>
            Manga<span>Libre</span>
          </Link>
          <p>{l("Манга Либре (MangaLibre, Мангалибре) — манга, манхва и маньхуа в удобном онлайн-ридере.", "MangaLibre — manga, manhwa, and manhua in a convenient online reader.")}</p>
          {telegramUrl && (
            <a
              href={telegramUrl}
              className="site-footer__telegram"
              target="_blank"
              rel="noopener noreferrer"
            >
              <Send aria-hidden="true" />
              <span>{t("telegram")}</span>
            </a>
          )}
        </div>

        <nav aria-label={l("Правовая информация", "Legal information")}>
          {legalLinks.map((link) => (
            <Link key={link.href} href={link.href}>{l(link.ru, link.en)}</Link>
          ))}
        </nav>

        <div className="site-footer__contact">
          <span>{l("Вопросы и обращения", "Questions and inquiries")}</span>
          <a href={`mailto:${LEGAL_EMAIL}`}>{LEGAL_EMAIL}</a>
          <small>© {new Date().getFullYear()} {SITE_NAME}</small>
        </div>
      </div>
      <div className="site-footer__support-row">
        <div className="site-footer__support-copy">
          <span>{l("Читательская поддержка", "Reader support")}</span>
          <p>{l("MangaLibre развивается благодаря поддержке читателей.", "MangaLibre grows with the support of its readers.")}</p>
        </div>
        <Link href="/support">
          <span>{l("Поддержать проект", "Support the project")}</span>
          <span aria-hidden="true">→</span>
        </Link>
      </div>
      {HAS_SELLER_DETAILS && (
        <div className="site-footer__seller" aria-label={l("Реквизиты продавца", "Seller details")}>
          <span>{l("Продавец", "Seller")}</span>
          <p>
            <strong>{SELLER_LEGAL_NAME}</strong>
            <span>{l("ИНН", "Tax ID")} {SELLER_INN}</span>
            {SELLER_REGISTRATION_NUMBER && <span>{l("ОГРНИП / ОГРН", "Registration number")} {SELLER_REGISTRATION_NUMBER}</span>}
            {SELLER_LOCATION && <span>{SELLER_LOCATION}</span>}
            {SELLER_PHONE && <a href={`tel:${SELLER_PHONE.replace(/[^+\d]/g, "")}`}>{SELLER_PHONE}</a>}
          </p>
        </div>
      )}
    </footer>
  );
}
