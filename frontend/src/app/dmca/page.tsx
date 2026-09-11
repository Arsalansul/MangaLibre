import type { Metadata } from "next";
import Link from "next/link";
import { LegalPage } from "@/components/legal-page";
import { LEGAL_EMAIL, SITE_NAME, SITE_URL } from "@/lib/legal";

export const metadata: Metadata = {
  title: `DMCA Policy · ${SITE_NAME}`,
  description: `DMCA notice procedure for ${SITE_NAME}.`,
};

export default function DmcaPage() {
  return (
    <LegalPage eyebrow="Copyright notice procedure" title="DMCA Policy" description="This page explains how copyright owners may report allegedly infringing material available through MangaLibre.">
      <section>
        <h2>Copyright notice</h2>
        <p>If you own copyright in material available at <a href={SITE_URL}>{SITE_URL}</a>, or are authorized to act for the owner, send a written notice to <a href={`mailto:${LEGAL_EMAIL}`}>{LEGAL_EMAIL}</a>.</p>
      </section>
      <section>
        <h2>Required information</h2>
        <ol>
          <li>Your physical or electronic signature.</li>
          <li>Identification of the copyrighted work, or a representative list if the notice covers several works.</li>
          <li>The exact URL of each allegedly infringing item and enough information for us to locate it.</li>
          <li>Your name and sufficient contact information.</li>
          <li>A statement that you have a good-faith belief that the disputed use is not authorized by the owner, its agent, or the law.</li>
          <li>A statement that the notice is accurate and that you are authorized to act for the owner.</li>
        </ol>
      </section>
      <section>
        <h2>Review and removal</h2>
        <p>After receiving a complete notice, {SITE_NAME} will review it and may remove or disable access to the identified material. We may notify the user who supplied the material and accept a counter-notice where applicable.</p>
      </section>
      <section>
        <h2>Russian-language procedure</h2>
        <p>For the main notice procedure and submission guidance in Russian, see <Link href="/copyright">Правообладателям</Link>. A DMCA notice does not replace any mandatory procedure under applicable local law.</p>
      </section>
    </LegalPage>
  );
}
