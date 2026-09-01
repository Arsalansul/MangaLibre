import { Header } from "@/components/header";
import { HomeSurface } from "@/components/home-surface";
import { fetchNew, fetchPopular } from "@/lib/api";

export const dynamic = "force-dynamic";

export default async function HomePage() {
  const [popular, newest] = await Promise.all([
    fetchPopular(10).catch(() => null),
    fetchNew(12).catch(() => null),
  ]);

  return (
    <div className="min-h-screen">
      <Header />

      <HomeSurface popular={popular?.items ?? []} newest={newest?.items ?? []} />
    </div>
  );
}
