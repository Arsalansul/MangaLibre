"use client";

import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { useRouter } from "next/navigation";
import Link from "next/link";
import { Camera, CheckCircle2, ExternalLink, Frame, Globe2, Link2, Send, Trash2, Unlink } from "lucide-react";
import { useMutation, useQuery, useQueryClient } from "react-query";
import { Header } from "@/components/header";
import { FramedAvatar } from "@/components/framed-avatar";
import { fetchExternalAccounts, fetchMe, fetchPersonalProfileStats, fetchProfilePrivacy, removeProfileAvatar, startTelegramAccountLink, startVkAccountLink, unlinkExternalAccount, updateProfilePrivacy, uploadProfileAvatar } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { localize, useUiLocale } from "@/stores/ui-locale";
import type { ExternalAccountProvider, PersonalProfileStats, ProfilePrivacy } from "@/types/types";
import styles from "./profile.module.css";

const STATUS_KEYS = ["reading", "completed", "plan_to_read", "on_hold", "dropped"] as const;
const MAX_AVATAR_BYTES = 5 * 1024 * 1024;
const number = (value: number, locale: "ru" | "en", digits = 0) => new Intl.NumberFormat(locale === "ru" ? "ru-RU" : "en-US", { maximumFractionDigits: digits }).format(value);
const level = (value: number, max: number) => !value ? 0 : max <= 1 ? 2 : Math.min(4, Math.max(1, Math.ceil(value / max * 4)));

function ProfileSkeleton() { return <div className={styles.skeleton} aria-hidden="true"><div /><div /><div /><div /></div>; }

function ReadingProfile({ stats, locale }: { stats: PersonalProfileStats; locale: "ru" | "en" }) {
  const l = (ru: string, en: string) => localize(locale, ru, en);
  const activityScroll = useRef<HTMLDivElement>(null);
  const activityScrollTouched = useRef(false);
  const totalActivity = stats.activity.reduce((sum, day) => sum + day.chapters_read, 0);
  const maxActivity = Math.max(0, ...stats.activity.map((day) => day.chapters_read));
  const maxStatus = Math.max(1, ...STATUS_KEYS.map((key) => stats.library_statuses[key]));
  const maxGenre = Math.max(1, ...stats.top_genres.map((genre) => genre.title_count));
  const isNewReader = stats.summary.chapters_read === 0 && stats.summary.titles_in_library === 0;
  const dateLocale = locale === "ru" ? "ru-RU" : "en-US";
  const monthLabels = stats.activity.reduce<Array<{ index: number; label: string }>>((labels, day, index) => {
    const label = new Intl.DateTimeFormat(dateLocale, { month: "short" }).format(new Date(`${day.date}T12:00:00`));
    if (!labels.length || labels[labels.length - 1].label !== label) labels.push({ index, label });
    return labels;
  }, []);
  const weekdayLabels = stats.activity.slice(0, 7).map((day) => new Intl.DateTimeFormat(dateLocale, { weekday: "short" }).format(new Date(`${day.date}T12:00:00`)));
  const statusLabels = { reading: l("Читаю", "Reading"), completed: l("Прочитано", "Completed"), plan_to_read: l("В планах", "Plan to read"), on_hold: l("Отложено", "On hold"), dropped: l("Брошено", "Dropped") };

  useLayoutEffect(() => {
    const scroller = activityScroll.current;
    if (!scroller) return;
    activityScrollTouched.current = false;
    const showLatest = () => {
      if (!activityScrollTouched.current && scroller.scrollWidth > scroller.clientWidth) {
        scroller.scrollLeft = scroller.scrollWidth - scroller.clientWidth;
      }
    };
    showLatest();
    const observer = new ResizeObserver(showLatest);
    observer.observe(scroller);
    return () => observer.disconnect();
  }, [stats.activity]);

  return <>
    <section className={styles.ledger} aria-labelledby="reading-ledger-title">
      <div className={styles.ledgerMain}><h2 id="reading-ledger-title">{l("Ваша история складывается из", "Your story is written in")} <em>{l("глав", "chapters")}</em></h2><div className={styles.primaryStat}><strong>{number(stats.summary.chapters_read, locale)}</strong><span>{l("глав прочитано за всё время", "chapters read all time")}</span></div></div>
      <div className={styles.ledgerSide} aria-label={l("Ключевые показатели", "Key metrics")}>
        <div className={styles.statLine}><span>{l("В библиотеке", "In your library")}</span><strong>{number(stats.summary.titles_in_library, locale)}</strong><small>{l("тайтлов", "titles")}</small></div>
        <div className={styles.statLine}><span>{l("Средняя оценка", "Average rating")}</span><strong>{stats.summary.average_rating == null ? "—" : number(stats.summary.average_rating, locale, 1)}</strong><small>{l("из 10", "out of 10")}</small></div>
        <div className={styles.statLine}><span>{l("Оценено", "Rated")}</span><strong>{number(stats.summary.rated_titles, locale)}</strong><small>{l("тайтлов", "titles")}</small></div>
      </div>
    </section>
    <section className={styles.section} aria-labelledby="activity-title">
      <div className={styles.sectionHeading}><h2 id="activity-title">{l("Ритм чтения", "Reading rhythm")}</h2><p>{l("Один квадрат показывает, сколько глав вы завершили за день.", "Each square shows how many chapters you completed that day.")}</p></div>
      <div className={styles.activityWrap}>{isNewReader ? <div className={styles.emptyActivity}><strong>{l("Начните первую главу", "Start your first chapter")}</strong><p>{l("Здесь появится ритм вашего чтения за последние 13 недель.", "Your reading rhythm for the last 13 weeks will appear here.")}</p></div> : <>
        <div className={styles.activityMeta}><strong>{number(totalActivity, locale)} {l("глав", "chapters")}</strong><span>{l("за последние 13 недель", "in the last 13 weeks")}</span></div>
        <div ref={activityScroll} className={styles.heatmapScroll} tabIndex={0} aria-label={l("Календарь активности за последние 13 недель. Сначала показаны последние недели.", "Activity calendar for the last 13 weeks. The latest weeks are shown first.")} onPointerDown={() => { activityScrollTouched.current = true; }} onWheel={(event) => { if (event.deltaX || event.shiftKey) activityScrollTouched.current = true; }} onKeyDown={(event) => { if (["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) activityScrollTouched.current = true; }}><div className={styles.calendar}>
          <div className={styles.months} aria-hidden="true">{monthLabels.map(({ index, label }) => <span key={`${label}-${index}`} style={{ gridColumnStart: Math.floor(index / 7) + 1 }}>{label}</span>)}</div>
          <div className={styles.weekdays} aria-hidden="true">{weekdayLabels.map((label, index) => <span key={label}>{index % 2 === 0 ? label : ""}</span>)}</div>
          <div className={styles.heatmap}>{stats.activity.map((day) => { const dateLabel = new Intl.DateTimeFormat(dateLocale, { day: "numeric", month: "long" }).format(new Date(`${day.date}T12:00:00`)); const label = day.chapters_read === 0 ? l(`${dateLabel} — главы не прочитаны`, `${dateLabel} — no chapters read`) : l(`${dateLabel} — прочитано глав: ${day.chapters_read}`, `${dateLabel} — chapters read: ${day.chapters_read}`); return <span key={day.date} className={styles.day} data-level={level(day.chapters_read, maxActivity)} title={label} aria-label={label} />; })}</div>
        </div></div><div className={styles.legend} aria-hidden="true"><span>{l("меньше", "less")}</span>{[0, 1, 2, 3, 4].map((item) => <i key={item} data-level={item} />)}<span>{l("больше", "more")}</span></div>
      </>}</div>
    </section>
    <section className={`${styles.section} ${styles.analysisGrid}`} aria-label={l("Состав библиотеки и жанры", "Library composition and genres")}>
      <article><h2>{l("Библиотека", "Library")}</h2><div className={styles.libraryTotal}><strong>{number(stats.summary.titles_in_library, locale)}</strong><span>{l("тайтлов", "titles")}</span></div><div className={styles.statusList}>{STATUS_KEYS.map((key) => <div className={styles.statusRow} key={key}><span>{statusLabels[key]}</span><div className={styles.track}><i style={{ width: `${stats.library_statuses[key] / maxStatus * 100}%` }} /></div><span>{stats.library_statuses[key]}</span></div>)}</div>{stats.summary.titles_in_library === 0 && <a className={styles.inlineLink} href="/catalog">{l("Выбрать первый тайтл", "Choose your first title")} →</a>}</article>
      <article><h2>{l("Ваши жанры", "Your genres")}</h2>{stats.top_genres.length ? stats.top_genres.map((genre) => <div className={styles.genreRow} key={genre.id}><span>{genre.name}</span><div className={styles.track}><i style={{ width: `${genre.title_count / maxGenre * 100}%` }} /></div><strong>{genre.title_count} · {number(genre.percent, locale)}%</strong></div>) : <p className={styles.genreEmpty}>{l("Жанры появятся, когда в библиотеке будут тайтлы.", "Genres will appear when you add titles to your library.")}</p>}{stats.top_genres.length > 0 && <p className={styles.genreNote}>{l("Один тайтл может относиться к нескольким жанрам, поэтому сумма долей может превышать 100%.", "One title can belong to several genres, so percentages may total more than 100%.")}</p>}</article>
    </section>
  </>;
}

export default function ProfilePage() {
  const router = useRouter(); const queryClient = useQueryClient();
  const { isAuthenticated, user, loadFromStorage, logout, setUser } = useAuth();
  const locale = useUiLocale((state) => state.locale); const l = (ru: string, en: string) => localize(locale, ru, en);
  const avatarInput = useRef<HTMLInputElement>(null); const [telegramPending, setTelegramPending] = useState(false); const [actionError, setActionError] = useState(""); const [avatarError, setAvatarError] = useState(""); const [callbackState, setCallbackState] = useState<string | null>(null);
  useEffect(() => { loadFromStorage(); }, [loadFromStorage]);
  useEffect(() => { const url = new URL(window.location.href); const external = url.searchParams.get("external"); if (!external) return; setCallbackState(external); url.searchParams.delete("external"); window.history.replaceState({}, "", `${url.pathname}${url.search}${url.hash}`); }, []);
  const { data: me } = useQuery("me", fetchMe, { enabled: isAuthenticated });
  const statsQuery = useQuery("personal-profile-stats", fetchPersonalProfileStats, { enabled: isAuthenticated });
  const privacyQuery = useQuery("profile-privacy", fetchProfilePrivacy, { enabled: isAuthenticated });
  const externalQuery = useQuery("external-accounts", fetchExternalAccounts, { enabled: isAuthenticated, refetchInterval: telegramPending ? 2500 : false, onSuccess: (data) => { if (telegramPending && data.accounts.some((account) => account.provider === "telegram")) setTelegramPending(false); } });
  const displayUser = me ?? user;
  const accounts = useMemo(() => new Map(externalQuery.data?.accounts.map((account) => [account.provider, account]) ?? []), [externalQuery.data]);
  const avatarMutation = useMutation(uploadProfileAvatar, { onMutate: () => setAvatarError(""), onSuccess: (updated) => { setUser(updated); queryClient.setQueryData("me", updated); }, onError: () => setAvatarError(l("Не удалось загрузить изображение. Проверьте формат и размер.", "Could not upload the image. Check its format and size.")) });
  const avatarRemove = useMutation(removeProfileAvatar, { onMutate: () => setAvatarError(""), onSuccess: (updated) => { setUser(updated); queryClient.setQueryData("me", updated); }, onError: () => setAvatarError(l("Не удалось удалить аватар.", "Could not remove the avatar.")) });
  const privacyMutation = useMutation(updateProfilePrivacy, { onSuccess: (updated) => { queryClient.setQueryData("profile-privacy", updated); } });
  const changePrivacy = (key: keyof ProfilePrivacy, value: boolean) => { if (privacyQuery.data) privacyMutation.mutate({ ...privacyQuery.data, [key]: value }); };
  const onAvatar = (file?: File) => { if (!file) return; if (!file.type.startsWith("image/") || file.size > MAX_AVATAR_BYTES) { setAvatarError(l("Выберите изображение размером до 5 МБ.", "Choose an image up to 5 MB.")); return; } avatarMutation.mutate(file); };
  const telegramLink = useMutation(startTelegramAccountLink, { onMutate: () => setActionError(""), onSuccess: ({ url }) => { setTelegramPending(true); window.open(url, "_blank", "noopener,noreferrer"); }, onError: () => setActionError(l("Не удалось создать ссылку Telegram. Попробуйте ещё раз.", "Could not create a Telegram link. Please try again.")) });
  const vkLink = useMutation(startVkAccountLink, { onMutate: () => setActionError(""), onSuccess: ({ url }) => window.location.assign(url), onError: () => setActionError(l("Не удалось начать подключение VK. Попробуйте ещё раз.", "Could not start VK linking. Please try again.")) });
  const unlink = useMutation((provider: ExternalAccountProvider) => unlinkExternalAccount(provider), { onMutate: () => setActionError(""), onSuccess: () => queryClient.invalidateQueries("external-accounts"), onError: () => setActionError(l("Не удалось отключить аккаунт. Попробуйте ещё раз.", "Could not disconnect the account. Please try again.")) });
  useEffect(() => { if (callbackState) queryClient.invalidateQueries("external-accounts"); }, [callbackState, queryClient]);
  if (!isAuthenticated) return <div className="min-h-screen"><Header /><main className={styles.signedOut}><p>{l("Войдите, чтобы увидеть профиль", "Sign in to view your profile")}</p><a href="/login?next=%2Fprofile">{l("Войти", "Sign in")} →</a></main></div>;

  const providerRow = (provider: ExternalAccountProvider, title: string, description: string, enabled: boolean) => { const account = accounts.get(provider); const busy = provider === "telegram" ? telegramLink.isLoading : vkLink.isLoading; return <li className={styles.providerRow} key={provider}><div className={styles.providerCopy}><span className={styles.providerIcon} aria-hidden="true">{provider === "telegram" ? <Send /> : "VK"}</span><div><div className={styles.providerTitle}><h3>{title}</h3>{account && <span><CheckCircle2 />{l("Подключён", "Connected")}</span>}</div><p>{account ? account.display_name || (account.username ? `@${account.username}` : l("Аккаунт подтверждён", "Account verified")) : description}</p>{provider === "telegram" && telegramPending && !account && <p className={styles.pending} role="status">{l("Ожидаем подтверждение в боте…", "Waiting for confirmation in the bot…")}</p>}</div></div>{account ? <button className="btn btn-secondary" onClick={() => unlink.mutate(provider)} disabled={unlink.isLoading}><Unlink />{l("Отключить", "Disconnect")}</button> : <button className="btn btn-secondary" onClick={() => provider === "telegram" ? telegramLink.mutate() : vkLink.mutate()} disabled={!enabled || busy} title={!enabled ? l("Интеграция ещё не настроена администратором", "The integration has not been configured yet") : undefined}>{provider === "telegram" ? <ExternalLink /> : <Link2 />}{!enabled ? l("Скоро", "Coming soon") : busy ? l("Открываем…", "Opening…") : l("Подключить", "Connect")}</button>}</li>; };
  const callbackMessage = callbackState === "vk-success" ? l("VK успешно привязан.", "VK has been linked.") : callbackState?.startsWith("vk-") ? l("Не удалось привязать VK. Запустите подключение ещё раз.", "VK could not be linked. Start the connection again.") : "";

  return <div className="min-h-screen"><Header /><main className={styles.page}>
    <section className={styles.profileHead} aria-labelledby="profile-title"><div className={styles.avatarWrap}><FramedAvatar src={displayUser?.avatar} fallback={displayUser?.username?.[0]?.toUpperCase() ?? "?"} frame={displayUser?.active_avatar_frame} /><button type="button" className={styles.avatarButton} onClick={() => avatarInput.current?.click()} aria-label={l("Изменить аватар", "Change avatar")} disabled={avatarMutation.isLoading}><Camera /></button><input ref={avatarInput} className={styles.visuallyHidden} type="file" accept="image/png,image/jpeg,image/webp,image/gif" onChange={(event) => { onAvatar(event.target.files?.[0]); event.currentTarget.value = ""; }} /></div><div className={styles.profileCopy}><h1 id="profile-title">{displayUser?.username}</h1><p>{l("Ваш личный читательский профиль", "Your personal reading profile")}</p>{avatarError && <p className={styles.errorText} role="alert">{avatarError}</p>}</div><div className={styles.avatarActions}><Link className={`btn btn-primary ${styles.frameStoreLink}`} href="/profile/libra#frame-shop-title"><Frame />{displayUser?.active_avatar_frame ? l("Сменить рамку", "Change frame") : l("Подобрать рамку", "Choose a frame")}</Link><button className="btn btn-secondary" type="button" onClick={() => avatarInput.current?.click()} disabled={avatarMutation.isLoading}>{avatarMutation.isLoading ? l("Загружаем…", "Uploading…") : l("Изменить аватар", "Change avatar")}</button>{displayUser?.avatar && <button className={styles.removeAvatar} type="button" onClick={() => avatarRemove.mutate()} disabled={avatarRemove.isLoading}><Trash2 />{l("Удалить", "Remove")}</button>}</div></section>
    {statsQuery.isLoading ? <ProfileSkeleton /> : statsQuery.isError || !statsQuery.data ? <section className={styles.errorState} role="alert"><h2>{l("Статистика сейчас недоступна", "Statistics are unavailable")}</h2><p>{l("Ваши данные сохранены. Попробуйте загрузить их ещё раз.", "Your data is safe. Try loading it again.")}</p><button className="btn btn-secondary" onClick={() => statsQuery.refetch()} disabled={statsQuery.isFetching}>{statsQuery.isFetching ? l("Повторяем…", "Retrying…") : l("Повторить", "Try again")}</button></section> : <ReadingProfile stats={statsQuery.data} locale={locale} />}
    <section className={styles.privacy} aria-labelledby="privacy-title"><div className={styles.settingsIntro}><h2 id="privacy-title">{l("Публичный профиль", "Public profile")}</h2><p>{l("Вы решаете, что другие читатели увидят по ссылке. Email и подключённые аккаунты всегда остаются приватными.", "You decide what other readers see. Your email and connected accounts always stay private.")}</p>{privacyQuery.data?.is_public && displayUser && <a className={styles.publicLink} href={`/user/${encodeURIComponent(displayUser.username)}`}><Globe2 />{l("Открыть публичную страницу", "Open public page")}</a>}</div><div className={styles.privacyControls}>{privacyQuery.isLoading ? <p className={styles.privacyState}>{l("Загружаем настройки…", "Loading settings…")}</p> : privacyQuery.isError || !privacyQuery.data ? <button className="btn btn-secondary" onClick={() => privacyQuery.refetch()}>{l("Повторить загрузку", "Try again")}</button> : <><label className={styles.masterToggle}><span><strong>{l("Показывать профиль", "Make profile public")}</strong><small>{privacyQuery.data.is_public ? l("Страница доступна всем по ссылке", "Anyone with the link can view it") : l("Сейчас профиль видите только вы", "Only you can see the profile")}</small></span><input type="checkbox" checked={privacyQuery.data.is_public} onChange={(event) => changePrivacy("is_public", event.target.checked)} disabled={privacyMutation.isLoading} /></label><fieldset disabled={!privacyQuery.data.is_public || privacyMutation.isLoading}><legend>{l("Что показывать", "What to show")}</legend>{([["show_activity", l("Активность, прочитанные главы и участие в рейтинге серий", "Activity, chapters read and streak leaderboard participation")], ["show_library", l("Состав библиотеки", "Library composition")], ["show_ratings", l("Оценки", "Ratings")], ["show_genres", l("Любимые жанры", "Favourite genres")]] as Array<[keyof ProfilePrivacy, string]>).map(([key, label]) => <label className={styles.sectionToggle} key={key}><span>{label}</span><input type="checkbox" checked={privacyQuery.data[key]} onChange={(event) => changePrivacy(key, event.target.checked)} /></label>)}</fieldset>{privacyMutation.isError && <p className={styles.errorText} role="alert">{l("Не удалось сохранить настройку. Попробуйте ещё раз.", "Could not save this setting. Try again.")}</p>}</>}</div></section>
    <section className={styles.settings} aria-labelledby="settings-title"><div className={styles.settingsIntro}><h2 id="settings-title">{l("Настройки аккаунта", "Account settings")}</h2><p>{l("Служебные действия отделены от читательской статистики, но остаются под рукой.", "Account actions stay separate from your reading statistics, yet close at hand.")}</p></div><div><div className={styles.accountRow}><div><strong>Email</strong><small>{displayUser?.email}</small></div></div>{(callbackMessage || actionError) && <div className={`${styles.notice} ${callbackState === "vk-success" && !actionError ? styles.noticeSuccess : styles.noticeError}`} role="status">{actionError || callbackMessage}</div>}{externalQuery.isLoading ? <div className={styles.providerState} role="status">{l("Загружаем подключения…", "Loading connected accounts…")}</div> : externalQuery.isError || !externalQuery.data ? <div className={styles.providerState} role="alert"><strong>{l("Не удалось загрузить подключения", "Could not load connected accounts")}</strong><button type="button" onClick={() => externalQuery.refetch()} disabled={externalQuery.isFetching}>{externalQuery.isFetching ? l("Повторяем…", "Retrying…") : l("Повторить", "Try again")}</button></div> : <ul className={styles.providers}>{providerRow("telegram", "Telegram", l("Подтверждение проходит в личном диалоге с ботом MangaLibre.", "Verification happens in a private chat with the MangaLibre bot."), externalQuery.data.telegram_enabled)}{providerRow("vk", "VK ID", l("MangaLibre получит только подтверждённый идентификатор и имя профиля.", "MangaLibre receives only your verified identifier and profile name."), externalQuery.data.vk_enabled)}</ul>}<div className={styles.sessionRow}><div><strong>{l("Сеанс MangaLibre", "MangaLibre session")}</strong><small>{l("Вы вошли на этом устройстве", "You are signed in on this device")}</small></div><button type="button" onClick={() => { logout(); router.push("/"); }}>{l("Выйти", "Sign out")}</button></div></div></section>
  </main></div>;
}
