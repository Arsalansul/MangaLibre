import type { MetadataRoute } from "next";
import { SITE_URL } from "@/lib/legal";

const SITEMAP_PAGE_SIZE = 45_000;
// Keep the sitemap focused on pages meant to acquire search traffic. Utility,
// account, legal and user-generated pages remain reachable through navigation
// but do not compete with catalogue pages for crawl attention.
const STATIC_PATHS = ["", "/catalog"] as const;
type SitemapTitle = { id: number; updated_at: string | null };
const apiBaseUrl = process.env.API_URL_INTERNAL || process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

export const dynamic = "force-dynamic";

export async function GET(_request: Request, { params }: { params: { id: string } }) {
  const id = Number(params.id);
  if (!Number.isSafeInteger(id) || id < 0) return new Response("Not found", { status: 404 });

  const entries: MetadataRoute.Sitemap = id === 0
    ? STATIC_PATHS.map((path) => ({ url: `${SITE_URL}${path}` }))
    : [];
  try {
    const response = await fetch(
      `${apiBaseUrl}/api/catalog/sitemap?offset=${id * SITEMAP_PAGE_SIZE}&limit=${SITEMAP_PAGE_SIZE}`,
      { cache: "no-store" },
    );
    if (!response.ok) throw new Error(`Sitemap API returned ${response.status}`);
    const titles = await response.json() as SitemapTitle[];
    entries.push(...titles.map((title) => ({
      url: `${SITE_URL}/title/${title.id}`,
      ...(title.updated_at ? { lastModified: new Date(title.updated_at) } : {}),
    })));
  } catch {
    // Static discovery remains available while the catalogue API recovers.
  }

  const body = entries.map(({ url, lastModified }) => {
    const modified = lastModified ? `\n    <lastmod>${new Date(lastModified).toISOString()}</lastmod>` : "";
    return `  <url>\n    <loc>${escapeXml(url)}</loc>${modified}\n  </url>`;
  }).join("\n");
  const xml = `<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n${body}\n</urlset>`;
  return new Response(xml, { headers: { "Content-Type": "application/xml; charset=utf-8" } });
}

function escapeXml(value: string) {
  return value.replace(/[&<>"']/g, (character) => ({
    "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&apos;",
  })[character] ?? character);
}
