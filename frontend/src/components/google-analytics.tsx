"use client";

import Script from "next/script";
import { usePathname, useSearchParams } from "next/navigation";
import { useEffect, useState } from "react";

import { canUseAnalytics, trackPageView } from "@/lib/analytics.mjs";

const GA_MEASUREMENT_ID = process.env.NEXT_PUBLIC_GA_MEASUREMENT_ID?.trim() ?? "";
const ANALYTICS_ENABLED = process.env.NEXT_PUBLIC_ANALYTICS_ENABLED;

type GtagArgument = string | Date | Record<string, unknown>;

declare global {
  interface Window {
    dataLayer?: GtagArgument[][];
    gtag?: (...args: GtagArgument[]) => void;
  }
}

export function GoogleAnalytics() {
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const [analyticsEnabled, setAnalyticsEnabled] = useState(false);

  useEffect(() => {
    setAnalyticsEnabled(
      canUseAnalytics({
        enabled: ANALYTICS_ENABLED,
        measurementId: GA_MEASUREMENT_ID,
        hostname: window.location.hostname,
        nodeEnv: process.env.NODE_ENV,
      }),
    );
  }, []);

  useEffect(() => {
    if (!analyticsEnabled) return;

    window.dataLayer = window.dataLayer ?? [];
    window.gtag =
      window.gtag ??
      function gtag(...args: GtagArgument[]) {
        window.dataLayer?.push(args);
      };

    trackPageView({
      analyticsEnabled,
      gtag: (_command: string, pagePath: string) =>
        window.gtag?.("config", GA_MEASUREMENT_ID, { page_path: pagePath }),
      pathname,
      search: searchParams.toString(),
    });
  }, [analyticsEnabled, pathname, searchParams]);

  if (!analyticsEnabled) return null;

  return (
    <>
      <Script
        src={`https://www.googletagmanager.com/gtag/js?id=${GA_MEASUREMENT_ID}`}
        strategy="afterInteractive"
      />
      <Script id="google-analytics" strategy="afterInteractive">
        {`window.dataLayer = window.dataLayer || [];
function gtag(){dataLayer.push(arguments);}
gtag('js', new Date());`}
      </Script>
    </>
  );
}
