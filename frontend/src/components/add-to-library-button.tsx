"use client";

import { LibraryStatusControl } from "@/components/library-status-control";

export function AddToLibraryButton({ titleId, title }: { titleId: number; title?: string }) {
  return <LibraryStatusControl titleId={titleId} title={title} variant="button" />;
}
