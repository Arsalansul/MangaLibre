"use client";

import Link from "next/link";
import { usePathname } from "next/navigation";
import { Send } from "lucide-react";
import { LEGAL_EMAIL, SITE_NAME } from "@/lib/legal";
import { useTranslations } from "@/stores/ui-locale";

const telegramUrl = process.env.NEXT_PUBLIC_TELEGRAM_URL?.trim();

const legalLinks = [
  { href: "/copyright", label: "Правообладателям" },
  { href: "/dmca", label: "DMCA" },
  { href: "/terms", label: "Пользовательское соглашение" },
  { href: "/privacy", label: "Политика конфиденциальности" },
];

export function SiteFooter() {
  const pathname = usePathname();
  const { t } = useTranslations();

  // The reader owns the full viewport and has its own fixed navigation bar.
  if (pathname.startsWith("/read/")) return null;

  return (
    <footer className="site-footer">
      <div className="site-footer__inner">
        <div>
          <Link href="/" className="brand-mark" aria-label={`${SITE_NAME} — главная`}>
            Manga<span>Libre</span>
          </Link>
          <p>Манга, манхва и маньхуа в удобном онлайн-ридере.</p>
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

        <nav aria-label="Правовая информация">
          {legalLinks.map((link) => (
            <Link key={link.href} href={link.href}>{link.label}</Link>
          ))}
        </nav>

        <div className="site-footer__contact">
          <span>Вопросы и обращения</span>
          <a href={`mailto:${LEGAL_EMAIL}`}>{LEGAL_EMAIL}</a>
          <small>© {new Date().getFullYear()} {SITE_NAME}</small>
        </div>
      </div>
    </footer>
  );
}
