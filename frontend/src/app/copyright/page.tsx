import type { Metadata } from "next";
import { CopyrightContent } from "@/components/legal-documents";
import { SITE_NAME } from "@/lib/legal";

export const metadata: Metadata = {
  title: `Правообладателям · Copyright Owners · ${SITE_NAME}`,
  description: `Порядок обращения правообладателей в ${SITE_NAME}. Copyright notice procedure for ${SITE_NAME}.`,
};

export default function CopyrightPage() { return <CopyrightContent />; }
