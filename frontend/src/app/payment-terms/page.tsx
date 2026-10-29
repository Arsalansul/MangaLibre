import type { Metadata } from "next";
import { PaymentTermsContent } from "@/components/payment-terms";
import { SITE_NAME } from "@/lib/legal";

export const metadata: Metadata = {
  title: `Публичная оферта · ${SITE_NAME}`,
  description: "Публичная оферта о покупке, начислении и возврате Либр в MangaLibre.",
};

export default function PaymentTermsPage() {
  return <PaymentTermsContent />;
}
