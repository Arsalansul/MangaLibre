export default function SearchLoading() {
  return (
    <div className="min-h-screen">
      <main className="max-w-7xl mx-auto px-4 py-24 text-center text-muted-foreground">
        <UiText ru="Поиск…" en="Searching…" />
      </main>
    </div>
  );
}
import { UiText } from "@/components/ui-text";
