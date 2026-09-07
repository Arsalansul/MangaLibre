"use client";

import { useEffect, useRef, useState } from "react";
import { ArrowDown, ArrowUp, Check, Copy, Plus, Trash2 } from "lucide-react";
import { replaceTeamLinks, updateTeam, uploadTeamImage } from "@/lib/api";
import type { Team, TeamLink, TeamLinkKind } from "@/types/types";
import { TeamUploadsConfirmDialog } from "@/components/team-uploads-confirm-dialog";
import {
  IMAGE_MIME,
  LINK_KIND_LABELS,
  MAX_AVATAR_BYTES,
  MAX_BANNER_BYTES,
  formatBytes,
  saveErrorMessage,
} from "@/components/team-uploads-strings";
import styles from "../app/team/[slug]/uploads/team-uploads.module.css";

const DESCRIPTION_LIMIT = 1000;
const MAX_LINKS = 8;
const LINK_KINDS = Object.keys(LINK_KIND_LABELS) as TeamLinkKind[];

type Saved = "" | "ok" | string;

export function TeamUploadsProfile({ slug, team, onTeamChange }: {
  slug: string;
  team: Team;
  onTeamChange: (team: Team) => void;
}) {
  const [name, setName] = useState(team.name);
  const [description, setDescription] = useState(team.description);
  const [profileState, setProfileState] = useState<Saved>("");
  const [profileBusy, setProfileBusy] = useState(false);

  const [links, setLinks] = useState<TeamLink[]>(team.links);
  const [linksState, setLinksState] = useState<Saved>("");
  const [linksBusy, setLinksBusy] = useState(false);
  const [removingLink, setRemovingLink] = useState<number | null>(null);

  const [imageState, setImageState] = useState<Saved>("");
  const [copied, setCopied] = useState("");
  const avatarInput = useRef<HTMLInputElement>(null);
  const bannerInput = useRef<HTMLInputElement>(null);

  useEffect(() => {
    setName(team.name);
    setDescription(team.description);
    setLinks(team.links);
  }, [team]);

  const publicUrl = typeof window === "undefined" ? `/team/${slug}` : `${window.location.origin}/team/${slug}`;

  const saveProfile = async () => {
    setProfileBusy(true);
    setProfileState("");
    try {
      onTeamChange(await updateTeam(slug, { name: name.trim(), description }));
      setProfileState("ok");
    } catch (error) {
      setProfileState(saveErrorMessage(error));
    } finally {
      setProfileBusy(false);
    }
  };

  const saveLinks = async () => {
    setLinksBusy(true);
    setLinksState("");
    try {
      const saved = await replaceTeamLinks(slug, links.map((link) => ({
        kind: link.kind,
        url: link.url.trim(),
        label: link.label?.trim() || null,
      })));
      setLinks(saved);
      onTeamChange({ ...team, links: saved });
      setLinksState("ok");
    } catch (error) {
      setLinksState(saveErrorMessage(error));
    } finally {
      setLinksBusy(false);
    }
  };

  // Type and weight are checked here so a doomed 4 MB banner never leaves the
  // browser only to come back as a 413.
  const sendImage = async (kind: "avatar" | "banner", file: File | null) => {
    if (!file) return;
    const limit = kind === "avatar" ? MAX_AVATAR_BYTES : MAX_BANNER_BYTES;
    if (!IMAGE_MIME.includes(file.type)) {
      setImageState("Нужен файл JPEG, PNG или WebP.");
      return;
    }
    if (file.size > limit) {
      setImageState(`Файл ${formatBytes(file.size)} — больше ${formatBytes(limit)}. Пережмите картинку.`);
      return;
    }
    setImageState("");
    try {
      const response = await uploadTeamImage(slug, kind, file);
      onTeamChange({
        ...team,
        avatar_url: response.avatar_url ?? team.avatar_url,
        banner_url: response.banner_url ?? team.banner_url,
      });
      setImageState("ok");
    } catch (error) {
      setImageState(saveErrorMessage(error));
    }
  };

  const moveLink = (index: number, delta: number) => {
    setLinks((current) => {
      const next = [...current];
      const target = index + delta;
      if (target < 0 || target >= next.length) return current;
      [next[index], next[target]] = [next[target], next[index]];
      return next;
    });
    setLinksState("");
  };

  const patchLink = (index: number, patch: Partial<TeamLink>) => {
    setLinks((current) => current.map((link, position) => (position === index ? { ...link, ...patch } : link)));
    setLinksState("");
  };

  const status = (state: Saved) => {
    if (state === "") return null;
    if (state === "ok") return <span className={styles.saveOk}><Check aria-hidden="true" />Сохранено</span>;
    return <span className={styles.saveError}>{state}</span>;
  };

  return (
    <div className={styles.profile}>
      <section className={styles.profileBlock}>
        <h2>Идентификатор</h2>
        <div className={styles.slugRow}>
          <code>{slug}</code>
          <code>{publicUrl}</code>
          <button
            type="button"
            className={styles.iconButton}
            aria-label="Скопировать ссылку"
            onClick={() => {
              void navigator.clipboard?.writeText(publicUrl).then(
                () => setCopied("Ссылка скопирована"),
                () => setCopied("Не удалось скопировать ссылку"),
              );
            }}
          >
            <Copy aria-hidden="true" />
          </button>
          <span className={styles.saveOk} aria-live="polite">{copied}</span>
        </div>
        <p className={styles.hint}>Адрес команды менять нельзя — по нему уже могут стоять ссылки.</p>
      </section>

      <section className={styles.profileBlock}>
        <label className={styles.field}>
          Название команды
          <input className="input" maxLength={100} value={name} onChange={(event) => { setName(event.target.value); setProfileState(""); }} />
        </label>
      </section>

      <section className={styles.profileBlock}>
        <label className={styles.field}>
          Описание
          <textarea
            className="input"
            rows={6}
            style={{ resize: "vertical" }}
            maxLength={DESCRIPTION_LIMIT}
            value={description}
            onChange={(event) => { setDescription(event.target.value); setProfileState(""); }}
          />
          <span className={`${styles.counter} ${description.length >= 900 ? styles.counterWarn : ""}`}>
            {description.length} / {DESCRIPTION_LIMIT}
          </span>
        </label>
        <div className={styles.saveRow}>
          <button type="button" className="btn btn-primary" disabled={profileBusy} onClick={() => void saveProfile()}>
            {profileBusy ? "Сохраняем…" : "Сохранить профиль"}
          </button>
          <span aria-live="polite">{status(profileState)}</span>
        </div>
      </section>

      <section className={styles.profileBlock}>
        <h2>Аватар</h2>
        <div className={styles.mediaRow}>
          {team.avatar_url
            ? <img className={styles.avatarPreview} src={team.avatar_url} alt="" />
            : <span className={styles.avatarFallback} aria-hidden="true">{team.name.slice(0, 1)}</span>}
          <div className={styles.mediaButtons}>
            <button type="button" className={styles.ghostButton} onClick={() => avatarInput.current?.click()}>Заменить</button>
            <input
              ref={avatarInput}
              className={styles.visuallyHidden}
              type="file"
              accept="image/jpeg,image/png,image/webp"
              aria-label="Файл аватара"
              onChange={(event) => void sendImage("avatar", event.target.files?.[0] ?? null)}
            />
          </div>
        </div>
        <p className={styles.hint}>Квадрат, от 200×200, лучше 512×512. JPEG, PNG или WebP, до 1 МБ.</p>
      </section>

      <section className={styles.profileBlock}>
        <h2>Баннер</h2>
        {team.banner_url
          ? <img className={styles.bannerPreview} src={team.banner_url} alt="" />
          : <span className={styles.bannerFallback} aria-hidden="true" />}
        <div className={styles.mediaButtons} style={{ marginTop: 14 }}>
          <button type="button" className={styles.ghostButton} onClick={() => bannerInput.current?.click()}>Заменить</button>
          <input
            ref={bannerInput}
            className={styles.visuallyHidden}
            type="file"
            accept="image/jpeg,image/png,image/webp"
            aria-label="Файл баннера"
            onChange={(event) => void sendImage("banner", event.target.files?.[0] ?? null)}
          />
          <span aria-live="polite">{status(imageState)}</span>
        </div>
        <p className={styles.hint}>1600×400, до 2 МБ.</p>
      </section>

      <section className={styles.profileBlock}>
        <h2>Ссылки команды</h2>
        {links.map((link, index) => (
          <div className={styles.linkRow} key={index}>
            <span className={styles.linkMove}>
              <button type="button" aria-label={`Поднять ссылку ${index + 1}`} disabled={index === 0} onClick={() => moveLink(index, -1)}>
                <ArrowUp aria-hidden="true" />
              </button>
              <button type="button" aria-label={`Опустить ссылку ${index + 1}`} disabled={index === links.length - 1} onClick={() => moveLink(index, 1)}>
                <ArrowDown aria-hidden="true" />
              </button>
            </span>
            <select
              className="input"
              aria-label={`Вид ссылки ${index + 1}`}
              value={link.kind}
              onChange={(event) => patchLink(index, { kind: event.target.value as TeamLinkKind })}
            >
              {LINK_KINDS.map((kind) => <option key={kind} value={kind}>{LINK_KIND_LABELS[kind]}</option>)}
            </select>
            <input
              className="input"
              type="url"
              aria-label={`Адрес ссылки ${index + 1}`}
              placeholder="https://"
              value={link.url}
              onChange={(event) => patchLink(index, { url: event.target.value })}
            />
            <input
              className="input"
              aria-label={`Подпись ссылки ${index + 1}`}
              placeholder="Необязательно"
              value={link.label ?? ""}
              onChange={(event) => patchLink(index, { label: event.target.value })}
            />
            <button
              type="button"
              className={styles.linkDelete}
              aria-label={`Удалить ссылку ${index + 1}`}
              onClick={() => setRemovingLink(index)}
            >
              <Trash2 aria-hidden="true" />
            </button>
          </div>
        ))}

        <button
          type="button"
          className={styles.ghostButton}
          disabled={links.length >= MAX_LINKS}
          onClick={() => { setLinks((current) => [...current, { kind: "boosty", url: "", label: null }]); setLinksState(""); }}
        >
          <Plus className="h-4 w-4" aria-hidden="true" />Добавить ссылку
        </button>

        <p className={styles.hint} style={{ marginTop: 16 }}>Сохраняется весь список сразу.</p>
        <div className={styles.saveRow} style={{ marginTop: 8 }}>
          <button type="button" className="btn btn-primary" disabled={linksBusy} onClick={() => void saveLinks()}>
            {linksBusy ? "Сохраняем…" : "Сохранить ссылки"}
          </button>
          <span aria-live="polite">{status(linksState)}</span>
        </div>
      </section>

      <TeamUploadsConfirmDialog
        open={removingLink !== null}
        onOpenChange={(open) => { if (!open) setRemovingLink(null); }}
        title="Удалить ссылку?"
        description="Строка исчезнет из списка. Изменение вступит в силу после кнопки «Сохранить ссылки»."
        confirmLabel="Удалить ссылку"
        onConfirm={() => {
          setLinks((current) => current.filter((_, index) => index !== removingLink));
          setRemovingLink(null);
          setLinksState("");
        }}
      />
    </div>
  );
}
