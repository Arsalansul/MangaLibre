import type { Metadata } from "next";
import { DmcaContent } from "@/components/legal-documents";
import { SITE_NAME } from "@/lib/legal";

export const metadata: Metadata = {
  title: `Политика DMCA · DMCA Policy · ${SITE_NAME}`,
  description: `Порядок направления уведомлений DMCA в ${SITE_NAME}. DMCA notice procedure for ${SITE_NAME}.`,
};

export default function DmcaPage() { return <DmcaContent />; }
