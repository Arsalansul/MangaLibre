import type { Metadata } from "next";
import { PrivacyContent } from "@/components/legal-documents";
import { SITE_NAME } from "@/lib/legal";

export const metadata: Metadata = {
  title: `Политика конфиденциальности · Privacy Policy · ${SITE_NAME}`,
  description: `Как ${SITE_NAME} обрабатывает данные пользователей. How ${SITE_NAME} processes user data.`,
};

export default function PrivacyPage() { return <PrivacyContent />; }
