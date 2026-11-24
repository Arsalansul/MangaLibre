import type { Metadata } from "next";
import { Suspense } from "react";
import "./globals.css";
import { QueryProvider } from "@/lib/query-provider";
import { SiteFooter } from "@/components/site-footer";
import { AuthBoot } from "@/components/auth-boot";
import { BugReportButton } from "@/components/bug-report-button";
import { GoogleAnalytics } from "@/components/google-analytics";
import { SITE_URL } from "@/lib/legal";

export const metadata: Metadata = {
  metadataBase: new URL(SITE_URL),
  title: "MangaLibre — Манга Либре: манга онлайн",
  description:
    "MangaLibre (Мангалибре, или «Манга Либре») — каталог манги, манхвы и маньхуа для удобного чтения онлайн.",
  openGraph: {
    type: "website",
    url: SITE_URL,
    siteName: "MangaLibre",
    title: "MangaLibre — Манга Либре: манга онлайн",
    description:
      "Читайте мангу, манхву и маньхуа онлайн на MangaLibre — Манга Либре.",
  },
};

export default function RootLayout({
  children,
}: {
  children: React.ReactNode;
}) {
  return (
    <html lang="ru">
      <body className="min-h-screen bg-background text-foreground">
        <Suspense fallback={null}>
          <GoogleAnalytics />
        </Suspense>
        <QueryProvider>
          <AuthBoot />
          {children}
          <SiteFooter />
          <BugReportButton />
        </QueryProvider>
      </body>
    </html>
  );
}
