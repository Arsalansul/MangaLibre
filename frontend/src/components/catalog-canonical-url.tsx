"use client";

import { useEffect } from "react";
import { useRouter, useSearchParams } from "next/navigation";

const FILTER_KEYS = ["genre", "tag", "exclude_genre", "exclude_tag"] as const;

interface CatalogCanonicalUrlProps {
  applied?: Record<(typeof FILTER_KEYS)[number], string[]>;
}

/**
 * Put the vocabulary's own spelling of the filter back in the address bar.
 *
 * A catalogue link outlives the vocabulary it was written against: the merge
 * deleted the row `?genre=драма` named and folded the one `?genre=yuri` did.
 * The API answers both and says which rows it used, so the bookmark keeps
 * working -- but the dead spelling would otherwise ride along into every
 * link the reader copies next, and into the "drop this label" button, which
 * has to name a slug the vocabulary knows. Replacing rather than pushing:
 * the reader did not navigate, so this must not cost them a Back press.
 */
export function CatalogCanonicalUrl({ applied }: CatalogCanonicalUrlProps) {
  const router = useRouter();
  const searchParams = useSearchParams();

  useEffect(() => {
    if (!applied) return;
    const params = new URLSearchParams(searchParams.toString());
    let changed = false;
    for (const key of FILTER_KEYS) {
      const canonical = applied[key] ?? [];
      const current = params.getAll(key);
      if (current.length === canonical.length && current.every((value, index) => value === canonical[index])) {
        continue;
      }
      changed = true;
      params.delete(key);
      canonical.forEach((slug) => params.append(key, slug));
    }
    if (changed) router.replace(`/catalog?${params.toString()}`, { scroll: false });
  }, [applied, router, searchParams]);

  return null;
}
