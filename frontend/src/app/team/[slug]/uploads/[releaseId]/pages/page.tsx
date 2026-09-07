import { TeamUploadsPages } from "@/components/team-uploads-pages";

export const dynamic = "force-dynamic";

export default function TeamReleasePagesRoute({
  params,
  searchParams,
}: {
  params: { slug: string; releaseId: string };
  searchParams: { [key: string]: string | undefined };
}) {
  const releaseId = Number(params.releaseId);
  const titleId = Number(searchParams.title_id);
  return (
    <TeamUploadsPages
      slug={params.slug}
      releaseId={Number.isInteger(releaseId) && releaseId > 0 ? releaseId : 0}
      titleId={Number.isInteger(titleId) && titleId > 0 ? titleId : undefined}
    />
  );
}
