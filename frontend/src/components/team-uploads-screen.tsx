"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { Upload } from "lucide-react";
import { fetchTeam } from "@/lib/api";
import type { Team } from "@/types/types";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { useTeamAccess } from "@/components/team-uploads-access";
import { TeamUploadsForm } from "@/components/team-uploads-form";
import { TeamUploadsList } from "@/components/team-uploads-list";
import { TeamUploadsProfile } from "@/components/team-uploads-profile";
import styles from "../app/team/[slug]/uploads/team-uploads.module.css";

export function TeamUploadsScreen({ slug, initialTab }: { slug: string; initialTab: "releases" | "profile" }) {
  const access = useTeamAccess(slug, `/team/${slug}/uploads`);
  const [tab, setTab] = useState(initialTab);
  const [team, setTeam] = useState<Team | null>(null);
  const [teamError, setTeamError] = useState("");
  const [reloadToken, setReloadToken] = useState(0);

  useEffect(() => {
    if (access.state !== "granted") return;
    fetchTeam(slug).then(setTeam).catch(() => setTeamError("Не удалось загрузить данные команды."));
  }, [access.state, slug]);

  // The tab is in the URL so the profile form can be linked to, but switching
  // it must not cost a server round trip: replaceState, not router.replace.
  const changeTab = useCallback((value: string) => {
    const next = value === "profile" ? "profile" : "releases";
    setTab(next);
    const url = next === "profile" ? `/team/${slug}/uploads?tab=profile` : `/team/${slug}/uploads`;
    window.history.replaceState(window.history.state, "", url);
  }, [slug]);

  if (access.state === "checking") {
    return <main className={styles.page}><p className={styles.message}>Проверяем доступ…</p></main>;
  }
  if (access.state === "denied") return null;

  return (
    <main className={styles.page}>
      <header className={styles.heading}>
        <div>
          <h1>Загрузки команды</h1>
          <p>
            <Link className={styles.headingLink} href={`/team/${slug}`}>{team?.name ?? slug}</Link>
            {" — главы попадают в читалку сразу после загрузки."}
          </p>
        </div>
        <Upload aria-hidden="true" />
      </header>

      {teamError && <p className={styles.alertRow} role="alert">{teamError}</p>}

      <div className={styles.tabsRow}>
        <Tabs value={tab} onValueChange={changeTab}>
          <TabsList>
            <TabsTrigger className="h-11 px-4" value="releases">Релизы</TabsTrigger>
            <TabsTrigger className="h-11 px-4" value="profile">Профиль команды</TabsTrigger>
          </TabsList>

          <TabsContent value="releases">
            <TeamUploadsForm
              slug={slug}
              verified={team?.is_verified ?? false}
              onUploaded={() => setReloadToken((token) => token + 1)}
            />
            <TeamUploadsList slug={slug} reloadToken={reloadToken} />
          </TabsContent>

          <TabsContent value="profile">
            {team
              ? <TeamUploadsProfile slug={slug} team={team} onTeamChange={setTeam} />
              : <p className={styles.message}>Загружаем профиль команды…</p>}
          </TabsContent>
        </Tabs>
      </div>
    </main>
  );
}
