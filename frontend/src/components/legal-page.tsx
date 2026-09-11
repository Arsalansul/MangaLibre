import type { ReactNode } from "react";
import { Header } from "@/components/header";

type LegalPageProps = {
  eyebrow: string;
  title: string;
  description: string;
  children: ReactNode;
};

export function LegalPage({ eyebrow, title, description, children }: LegalPageProps) {
  return (
    <div className="min-h-screen">
      <Header />
      <main className="legal-page">
        <header className="legal-page__header">
          <span>{eyebrow}</span>
          <h1>{title}</h1>
          <p>{description}</p>
        </header>
        <article className="legal-document">{children}</article>
      </main>
    </div>
  );
}
