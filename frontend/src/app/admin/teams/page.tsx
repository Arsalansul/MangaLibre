"use client";

import { useCallback, useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { Check, Plus, Trash2, Users } from "lucide-react";
import {
  addTeamMember,
  createTeam,
  fetchMe,
  fetchTeamMembers,
  fetchTeams,
  removeTeamMember,
  searchUsers,
  setTeamVerified,
} from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { AdminTeamMember, AdminUser, Team } from "@/types/types";
import styles from "./teams.module.css";

// Team names are written in Russian and the slug is part of a URL, so the form
// offers a transliteration rather than making the administrator invent one. It
// is only a suggestion: the field stays editable and stops following the name
// the moment it is touched.
const CYRILLIC: Record<string, string> = {
  а: "a", б: "b", в: "v", г: "g", д: "d", е: "e", ё: "e", ж: "zh", з: "z", и: "i",
  й: "y", к: "k", л: "l", м: "m", н: "n", о: "o", п: "p", р: "r", с: "s", т: "t",
  у: "u", ф: "f", х: "h", ц: "ts", ч: "ch", ш: "sh", щ: "sch", ъ: "", ы: "y", ь: "",
  э: "e", ю: "yu", я: "ya",
};

function slugify(name: string): string {
  return name
    .toLowerCase()
    .split("")
    .map((letter) => (letter in CYRILLIC ? CYRILLIC[letter] : letter))
    .join("")
    .replace(/[^a-z0-9]+/g, "-")
    .replace(/^-+|-+$/g, "")
    .slice(0, 64);
}

const SLUG_PATTERN = /^[a-z0-9][a-z0-9-]*$/;

// Nothing is listed until two characters are typed. The list used to open
// with everybody on it, which reads fine against a handful of accounts and
// turns into a scrolling wall of arbitrary names on a site with a thousand.
const SEARCH_FROM = 2;

/** Search by username, then pick one. Used for the owner and for new members. */
function UserPicker({
  id,
  label,
  picked,
  onPick,
}: {
  id: string;
  label: string;
  picked: AdminUser | null;
  onPick: (user: AdminUser | null) => void;
}) {
  const [query, setQuery] = useState("");
  const [results, setResults] = useState<AdminUser[]>([]);

  const term = query.trim();
  const searching = term.length >= SEARCH_FROM;

  useEffect(() => {
    if (picked || !searching) {
      setResults([]);
      return;
    }
    // Every keystroke would be a request otherwise, and the list is short
    // enough that a pause reads as instant.
    const timer = setTimeout(() => {
      void searchUsers(term).then(setResults).catch(() => setResults([]));
    }, 250);
    return () => clearTimeout(timer);
  }, [picked, searching, term]);

  if (picked) {
    return (
      <div className={styles.picked}>
        <span>{label}</span>
        <strong>{picked.username}</strong>
        <button type="button" onClick={() => { onPick(null); setQuery(""); }}>Выбрать другого</button>
      </div>
    );
  }

  return (
    <div className={styles.picker}>
      <label htmlFor={id}>{label}</label>
      <input
        id={id}
        value={query}
        onChange={(event) => setQuery(event.target.value)}
        placeholder="Имя пользователя"
        autoComplete="off"
      />
      {searching ? (
        <ul>
          {results.map((user) => (
            <li key={user.id}>
              <button type="button" onClick={() => onPick(user)}>
                {user.username}
                {user.is_admin && <em>админ</em>}
              </button>
            </li>
          ))}
          {!results.length && <li className={styles.empty}>Никого не нашлось</li>}
        </ul>
      ) : (
        <p className={styles.hint}>Начните вводить имя — не меньше двух букв.</p>
      )}
    </div>
  );
}

export default function TeamsAdminPage() {
  const router = useRouter();
  const { user, isAuthenticated, loadFromStorage, setUser } = useAuth();
  const [authReady, setAuthReady] = useState(false);
  const [teams, setTeams] = useState<Team[]>([]);
  const [members, setMembers] = useState<Record<string, AdminTeamMember[]>>({});
  const [opened, setOpened] = useState<string | null>(null);
  const [name, setName] = useState("");
  const [slug, setSlug] = useState("");
  const [slugTouched, setSlugTouched] = useState(false);
  const [owner, setOwner] = useState<AdminUser | null>(null);
  const [candidate, setCandidate] = useState<AdminUser | null>(null);
  const [role, setRole] = useState<AdminTeamMember["role"]>("editor");
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");

  useEffect(() => { loadFromStorage(); setAuthReady(true); }, [loadFromStorage]);
  useEffect(() => {
    if (authReady && !isAuthenticated) router.replace("/login?next=%2Fadmin%2Fteams");
  }, [authReady, isAuthenticated, router]);
  useEffect(() => {
    if (user && !user.is_admin) router.replace("/");
  }, [router, user]);
  // A separate tab has its own in-memory Zustand state. Hydrate the user here
  // instead of relying on Header to happen to fetch it first.
  useEffect(() => {
    if (!isAuthenticated || user) return;
    void fetchMe().then(setUser).catch(() => {
      setMessage("Не удалось подтвердить доступ администратора. Войдите заново.");
    });
  }, [isAuthenticated, setUser, user]);

  const reload = useCallback(async () => {
    try {
      const { items } = await fetchTeams(1);
      setTeams(items);
    } catch {
      setMessage("Не удалось загрузить список команд.");
    }
  }, []);

  useEffect(() => {
    if (!isAuthenticated) return;
    void reload();
  }, [isAuthenticated, reload]);

  const loadMembers = async (teamSlug: string) => {
    try {
      const list = await fetchTeamMembers(teamSlug);
      setMembers((current) => ({ ...current, [teamSlug]: list }));
    } catch {
      setMessage(`Не удалось загрузить участников команды ${teamSlug}.`);
    }
  };

  const toggleOpen = async (teamSlug: string) => {
    if (opened === teamSlug) {
      setOpened(null);
      return;
    }
    setOpened(teamSlug);
    setCandidate(null);
    await loadMembers(teamSlug);
  };

  const submit = async () => {
    const wanted = (slugTouched ? slug : slugify(name)).trim();
    if (!name.trim()) {
      setMessage("Введите название команды.");
      return;
    }
    if (!SLUG_PATTERN.test(wanted) || wanted.length < 2) {
      setMessage("Slug: только латиница, цифры и дефис, минимум два символа.");
      return;
    }
    if (!owner) {
      setMessage("Выберите владельца: команда без него доступна только администратору.");
      return;
    }
    setBusy(true);
    try {
      const team = await createTeam({ slug: wanted, name: name.trim(), owner_user_id: owner.id });
      setTeams((current) => [team, ...current]);
      setMembers((current) => ({
        ...current,
        [team.slug]: [{ user_id: owner.id, username: owner.username, role: "owner" }],
      }));
      setOpened(team.slug);
      setName("");
      setSlug("");
      setSlugTouched(false);
      setOwner(null);
      setMessage(`Команда «${team.name}» создана. Владелец: ${owner.username}.`);
    } catch (error) {
      const status = (error as { response?: { status?: number } }).response?.status;
      setMessage(
        status === 409
          ? "Такой slug уже занят — выберите другой."
          : "Не удалось создать команду.",
      );
    } finally {
      setBusy(false);
    }
  };

  const verify = async (team: Team, isVerified: boolean) => {
    setTeams((current) => current.map((item) => (item.id === team.id ? { ...item, is_verified: isVerified } : item)));
    try {
      await setTeamVerified(team.slug, isVerified);
    } catch {
      setTeams((current) => current.map((item) => (item.id === team.id ? { ...item, is_verified: !isVerified } : item)));
      setMessage(`Не удалось изменить отметку у команды ${team.slug}.`);
    }
  };

  const invite = async (teamSlug: string) => {
    if (!candidate) return;
    setBusy(true);
    try {
      await addTeamMember(teamSlug, candidate.id, role);
      setCandidate(null);
      await loadMembers(teamSlug);
      setMessage(`${candidate.username} добавлен в команду ${teamSlug}.`);
    } catch {
      setMessage("Не удалось добавить участника.");
    } finally {
      setBusy(false);
    }
  };

  const expel = async (teamSlug: string, member: AdminTeamMember) => {
    if (!window.confirm(`Убрать ${member.username} из команды ${teamSlug}? Загружать главы за неё он больше не сможет.`)) return;
    setBusy(true);
    try {
      await removeTeamMember(teamSlug, member.user_id);
      await loadMembers(teamSlug);
    } catch {
      setMessage("Не удалось убрать участника.");
    } finally {
      setBusy(false);
    }
  };

  if (!isAuthenticated || !user) {
    return <main className={styles.page}><p className={styles.message}>Проверяем доступ…</p></main>;
  }
  if (!user.is_admin) return null;

  return (
    <main className={styles.page}>
      <header className={styles.heading}>
        <div>
          <h1>Команды переводчиков</h1>
          <p>
            Команды заводятся вручную: обычно они пишут владельцу сайта, и открытая
            форма регистрации просто заняла бы каталог пустыми slug&apos;ами.
            Участие в команде — это и есть роль переводчика, отдельного флага у пользователя нет.
          </p>
        </div>
        <Users aria-hidden="true" />
      </header>

      <section className={styles.workspace}>
        <form className={styles.createPanel} onSubmit={(event) => { event.preventDefault(); void submit(); }}>
          <h2>Новая команда</h2>
          <label>
            Название
            <input
              value={name}
              onChange={(event) => setName(event.target.value)}
              placeholder="Например, Лунный перевод"
            />
          </label>
          <label>
            Slug <span>адрес страницы</span>
            <input
              value={slugTouched ? slug : slugify(name)}
              onChange={(event) => { setSlugTouched(true); setSlug(event.target.value); }}
              placeholder="lunnyy-perevod"
              spellCheck={false}
            />
          </label>
          <UserPicker id="owner" label="Владелец" picked={owner} onPick={setOwner} />
          <button type="submit" disabled={busy}>
            <Plus aria-hidden="true" />
            {busy ? "Сохраняем…" : "Создать команду"}
          </button>
        </form>

        <div className={styles.results} aria-live="polite">
          {message && <p className={styles.message}>{message}</p>}
          <div className={styles.teams}>
            {teams.map((team) => (
              <article key={team.id} className={styles.team}>
                {team.avatar_url
                  ? <img src={team.avatar_url} alt="" />
                  : <div className={styles.avatarFallback} aria-hidden="true">{team.name.slice(0, 1)}</div>}
                <div className={styles.identity}>
                  <strong>{team.name}</strong>
                  <small>
                    /team/{team.slug} · тайтлов: {team.titles_count} · глав: {team.chapters_count}
                  </small>
                </div>
                <label className={styles.verify}>
                  <input
                    type="checkbox"
                    checked={team.is_verified}
                    onChange={(event) => void verify(team, event.target.checked)}
                  />
                  <Check aria-hidden="true" />
                  Проверена
                </label>
                <button type="button" onClick={() => void toggleOpen(team.slug)}>
                  {opened === team.slug ? "Свернуть" : "Участники"}
                </button>

                {opened === team.slug && (
                  <div className={styles.members}>
                    <ul>
                      {(members[team.slug] ?? []).map((member) => (
                        <li key={member.user_id}>
                          <span>{member.username}</span>
                          <em>{member.role === "owner" ? "владелец" : "редактор"}</em>
                          <button
                            type="button"
                            onClick={() => void expel(team.slug, member)}
                            disabled={busy}
                            aria-label={`Убрать ${member.username}`}
                          >
                            <Trash2 aria-hidden="true" />
                          </button>
                        </li>
                      ))}
                      {!(members[team.slug] ?? []).length && <li className={styles.empty}>Пока никого</li>}
                    </ul>
                    <div className={styles.invite}>
                      <UserPicker id={`invite-${team.slug}`} label="Добавить" picked={candidate} onPick={setCandidate} />
                      <label>
                        Роль
                        <select value={role} onChange={(event) => setRole(event.target.value as AdminTeamMember["role"])}>
                          <option value="editor">редактор</option>
                          <option value="owner">владелец</option>
                        </select>
                      </label>
                      <button type="button" onClick={() => void invite(team.slug)} disabled={busy || !candidate}>
                        Добавить
                      </button>
                    </div>
                  </div>
                )}
              </article>
            ))}
            {!teams.length && <p className={styles.message}>Команд пока нет.</p>}
          </div>
        </div>
      </section>
    </main>
  );
}
