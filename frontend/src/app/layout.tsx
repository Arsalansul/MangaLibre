import type { Metadata } from "next";
import { Suspense } from "react";
import "./globals.css";
import { QueryProvider } from "@/lib/query-provider";
import { SiteFooter } from "@/components/site-footer";
import { AuthBoot } from "@/components/auth-boot";
import { BugReportButton } from "@/components/bug-report-button";
import { GoogleAnalytics } from "@/components/google-analytics";

export const metadata: Metadata = {
  title: "MangaLibre — Манга онлайн",
  description: "Читай мангу, манхву и маньхуа онлайн",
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
