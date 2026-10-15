import type { Metadata } from "next";
import { TermsContent } from "@/components/legal-documents";
import { SITE_NAME } from "@/lib/legal";

export const metadata: Metadata = {
  title: `Пользовательское соглашение · Terms of Service · ${SITE_NAME}`,
  description: `Правила использования сервиса ${SITE_NAME}. Terms of Service for ${SITE_NAME}.`,
};

export default function TermsPage() { return <TermsContent />; }
