import type { Metadata } from "next";

/**
 * Pages that help readers use MangaLibre but are not useful search results.
 * `follow` keeps their ordinary links available for catalogue discovery.
 */
export const NOINDEX_METADATA: Metadata = {
  robots: {
    index: false,
    follow: true,
  },
};
