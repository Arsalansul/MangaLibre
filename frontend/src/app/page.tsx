import type { Metadata } from "next";
import { Header } from "@/components/header";
import { HomeSurface } from "@/components/home-surface";
import { fetchNew, fetchPopular } from "@/lib/api";
import { SITE_NAME, SITE_URL } from "@/lib/legal";

export const dynamic = "force-dynamic";
export const metadata: Metadata = { alternates: { canonical: "/" } };

const websiteStructuredData = {
  "@context": "https://schema.org",
  "@type": "WebSite",
  name: SITE_NAME,
  alternateName: ["Манга Либре", "Мангалибре", "mangalibre.com"],
  url: `${SITE_URL}/`,
};

export default async function HomePage() {
  const [popular, newest] = await Promise.all([
    fetchPopular(10).catch(() => null),
    fetchNew(12).catch(() => null),
  ]);

  return (
    <div className="min-h-screen">
      <script
        type="application/ld+json"
        dangerouslySetInnerHTML={{
          __html: JSON.stringify(websiteStructuredData).replace(/</g, "\\u003c"),
        }}
      />
      <Header />

      <HomeSurface popular={popular?.items ?? []} newest={newest?.items ?? []} />
    </div>
  );
}
