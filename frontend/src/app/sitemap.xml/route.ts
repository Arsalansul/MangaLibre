import { SITE_URL } from "@/lib/legal";

const SITEMAP_PAGE_SIZE = 45_000;
export const dynamic = "force-dynamic";
const apiBaseUrl =
  process.env.API_URL_INTERNAL ||
  process.env.NEXT_PUBLIC_API_URL ||
  "http://localhost:8000";

export async function GET() {
  let sitemapCount = 1;
  try {
    const response = await fetch(`${apiBaseUrl}/api/catalog/?page=1&limit=1`, {
      cache: "no-store",
    });
    if (response.ok) {
      const payload = await response.json() as { total: number };
      sitemapCount = Math.max(1, Math.ceil(payload.total / SITEMAP_PAGE_SIZE));
    }
  } catch {
    // A one-part index still exposes the static URLs if the API is down.
  }

  const entries = Array.from(
    { length: sitemapCount },
    (_, id) => `  <sitemap><loc>${SITE_URL}/sitemap/${id}</loc></sitemap>`,
  ).join("\n");
  const xml = `<?xml version="1.0" encoding="UTF-8"?>
<sitemapindex xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">
${entries}
</sitemapindex>`;

  return new Response(xml, {
    headers: { "Content-Type": "application/xml; charset=utf-8" },
  });
}
