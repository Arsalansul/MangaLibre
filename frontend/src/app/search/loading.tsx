import { Header } from "@/components/header";
import { SearchControls } from "@/components/search-controls";
import { UiText } from "@/components/ui-text";

export default function SearchLoading() {
  return <div className="min-h-screen">
    <Header />
    <main className="mx-auto max-w-7xl px-4 py-6">
      <h1 className="mb-6 text-2xl font-bold"><UiText ru="Результаты поиска" en="Search results" /></h1>
      <SearchControls initialQuery="" initialType="" />
      <p className="mt-8 text-sm text-muted-foreground"><UiText ru="Ищем в локальном каталоге…" en="Searching the local catalog…" /></p>
      <div className="mt-4 grid grid-cols-2 gap-4 sm:grid-cols-3 md:grid-cols-4 lg:grid-cols-5 xl:grid-cols-6" aria-hidden="true">
        {Array.from({ length: 6 }, (_, index) => <div key={index}><div className="aspect-[3/4] animate-pulse bg-muted" /><div className="mt-3 h-4 w-4/5 animate-pulse bg-muted" /><div className="mt-2 h-3 w-2/5 animate-pulse bg-muted" /></div>)}
      </div>
    </main>
  </div>;
}
