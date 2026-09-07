import type { Metadata } from "next";
import { notFound } from "next/navigation";
import { Header } from "@/components/header";
import { UiText } from "@/components/ui-text";
import { TeamDescription } from "@/components/team-description";
import { TeamLinks } from "@/components/team-links";
import { TeamMemberLink } from "@/components/team-member-link";
import { TeamStats } from "@/components/team-stats";
import { TeamTitles } from "@/components/team-titles";
import { TeamVerifiedBadge } from "@/components/team-verified-badge";
import { fetchTeam, fetchTeamTitles } from "@/lib/api";
import type { Team } from "@/types/types";
import styles from "./team-page.module.css";

export const dynamic = "force-dynamic";

const PER_PAGE = 24;

async function loadTeam(slug: string): Promise<Team | null> {
  return fetchTeam(slug).catch(() => null);
}

export async function generateMetadata({ params }: { params: { slug: string } }): Promise<Metadata> {
  const team = await loadTeam(params.slug);
  if (!team) return { title: "Команда не найдена · MangaLibre" };

  const description = team.description.slice(0, 160);
  return {
    title: `${team.name} — команда переводчиков · MangaLibre`,
    description: description || undefined,
    openGraph: {
      title: `${team.name} — команда переводчиков · MangaLibre`,
      description: description || undefined,
      images: team.banner_url ? [team.banner_url] : undefined,
    },
  };
}

export default async function TeamPage({ params }: { params: { slug: string } }) {
  const team = await loadTeam(params.slug);
  if (!team) notFound();

  const titles = await fetchTeamTitles(params.slug, 1, PER_PAGE).catch(() => ({ total: 0, items: [] }));
  const initial = team.name.trim().charAt(0).toUpperCase() || "?";

  return (
    <div className="min-h-screen">
      <Header />

      <main>
        {/* The banner is the one element allowed out of the content column. */}
        {team.banner_url ? (
          <div className={styles.banner}>
            <img src={team.banner_url} alt="" aria-hidden="true" />
            <div className={styles.bannerShade} aria-hidden="true" />
          </div>
        ) : (
          <div className={styles.bannerFallback} aria-hidden="true" />
        )}

        <div className={styles.page}>
          {/* The team name lives below the banner, on --background, where the
              contrast is known — never on an arbitrary uploaded picture. */}
          <div className={styles.avatar}>
            {team.avatar_url ? (
              <img src={team.avatar_url} alt="" />
            ) : (
              <span className={styles.avatarFallback} aria-hidden="true">{initial}</span>
            )}
          </div>

          <div className={styles.profile}>
            <div className={styles.profileMain}>
              <div className={styles.identity}>
                <div className={styles.identityMain}>
                  <h1 className={styles.name}>
                    {team.name}
                    {team.is_verified && <TeamVerifiedBadge className={styles.verified} />}
                  </h1>
                  <TeamStats
                    className={styles.stats}
                    titlesCount={team.titles_count}
                    chaptersCount={team.chapters_count}
                  />
                </div>
                <TeamMemberLink slug={team.slug} className={styles.uploadsLink} />
              </div>

              {team.description.trim() && (
                <TeamDescription
                  text={team.description}
                  className={styles.description}
                  openClassName={styles.descriptionOpen}
                  toggleClassName={styles.descriptionToggle}
                />
              )}
            </div>

            <TeamLinks
              links={team.links}
              classes={{
                title: styles.linksTitle,
                primary: styles.primaryLink,
                externalMark: styles.externalMark,
                chips: styles.chips,
                chip: styles.chip,
              }}
            />
          </div>

          <section className={styles.titles}>
            <div className={styles.titlesHead}>
              <h2><UiText ru="Тайтлы команды" en="Team titles" /></h2>
              {titles.total > 0 && <span className={styles.titlesCount}>{titles.total}</span>}
            </div>

            <TeamTitles
              slug={team.slug}
              initialItems={titles.items}
              total={titles.total}
              perPage={PER_PAGE}
              classes={{
                moreRow: styles.moreRow,
                moreButton: styles.moreButton,
                error: styles.error,
                empty: styles.empty,
                emptyAction: styles.emptyAction,
              }}
            />
          </section>
        </div>
      </main>
    </div>
  );
}
