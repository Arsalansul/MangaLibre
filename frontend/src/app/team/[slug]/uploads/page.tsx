import { TeamUploadsScreen } from "@/components/team-uploads-screen";

export const dynamic = "force-dynamic";

export default function TeamUploadsRoute({
  params,
  searchParams,
}: {
  params: { slug: string };
  searchParams: { [key: string]: string | undefined };
}) {
  return <TeamUploadsScreen slug={params.slug} initialTab={searchParams.tab === "profile" ? "profile" : "releases"} />;
}
