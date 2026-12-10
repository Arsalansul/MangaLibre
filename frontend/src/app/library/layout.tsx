import { NOINDEX_METADATA } from "@/lib/seo";

export const metadata = NOINDEX_METADATA;

export default function LibraryLayout({ children }: { children: React.ReactNode }) {
  return children;
}
