"use client";

import * as Dialog from "@radix-ui/react-dialog";
import Link from "next/link";
import { usePathname } from "next/navigation";
import { useEffect, useMemo, useRef, useState } from "react";
import { ChevronDown, Eye, EyeOff, MessageCircle, Pencil, Send, ThumbsDown, ThumbsUp, Trash2, X } from "lucide-react";
import { useAuth } from "@/lib/auth";
import { EmojiTextarea } from "@/components/emoji-textarea";
import { createComment, deleteComment, editComment, fetchTargetComments, reactToComment, removeCommentReaction, type CommentSort, type CommentTarget } from "@/lib/api";
import { localize, useUiLocale } from "@/stores/ui-locale";
import type { Comment } from "@/types/types";
import styles from "./comments-section.module.css";

interface Props {
  target: CommentTarget;
  initialComments?: Comment[];
  lazy?: boolean;
  tone?: "default" | "reader" | "panel";
  /** Told the size of the thread once it has actually been fetched. */
  onCount?: (count: number) => void;
}

// Сообщение / сообщения / сообщений -- and the teens go back to the last one,
// which is why a bare `count + " сообщений"` reads wrong for most numbers.
function ruMessages(value: number) {
  const hundreds = value % 100;
  const units = value % 10;
  if (hundreds >= 11 && hundreds <= 14) return "сообщений";
  if (units === 1) return "сообщение";
  if (units >= 2 && units <= 4) return "сообщения";
  return "сообщений";
}

export function CommentsSection({ target, initialComments, lazy = false, tone = "default", onCount }: Props) {
  const locale = useUiLocale((state) => state.locale);
  const l = (ru: string, en: string) => localize(locale, ru, en);
  const { isAuthenticated, user } = useAuth();
  const [comments, setComments] = useState(initialComments ?? []);
  const [sort, setSort] = useState<CommentSort>("newest");
  const [loading, setLoading] = useState(lazy || !initialComments);
  const [error, setError] = useState<string | null>(null);
  const [authOpen, setAuthOpen] = useState(false);
  const [text, setText] = useState("");
  const [spoiler, setSpoiler] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const sectionRef = useRef<HTMLElement | null>(null);
  const [enabled, setEnabled] = useState(!lazy);

  const count = useMemo(() => comments.reduce((total, comment) => total + 1 + comment.replies.length, 0), [comments]);

  useEffect(() => {
    if (!lazy || enabled) return;
    const section = sectionRef.current;
    if (!section || !("IntersectionObserver" in window)) {
      setEnabled(true);
      return;
    }
    const observer = new IntersectionObserver(
      ([entry]) => {
        if (entry.isIntersecting) {
          setEnabled(true);
          observer.disconnect();
        }
      },
      { rootMargin: "600px 0px" },
    );
    observer.observe(section);
    return () => observer.disconnect();
  }, [enabled, lazy]);

  useEffect(() => {
    if (!enabled) return;
    let active = true;
    setLoading(true);
    fetchTargetComments(target, sort)
      .then((result) => { if (active) { setComments(result); setError(null); } })
      .catch(() => { if (active) setError(l("Не удалось загрузить обсуждение", "Could not load the discussion")); })
      .finally(() => { if (active) setLoading(false); });
    return () => { active = false; };
  }, [enabled, target.id, target.type, sort]);

  // Only once the thread is in hand. A zero reported while it is still being
  // fetched would tell the reader "no comments" about a discussion nobody has
  // opened yet. Until then the reader has the counting endpoint to go on; this
  // corrects it with the thread actually on screen.
  useEffect(() => {
    if (!enabled || loading || error) return;
    onCount?.(count);
  }, [count, enabled, error, loading, onCount]);

  const requireAuth = () => {
    if (isAuthenticated) return true;
    setAuthOpen(true);
    return false;
  };

  const reload = async () => {
    setComments(await fetchTargetComments(target, sort));
  };

  const submit = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!requireAuth() || !text.trim()) return;
    setSubmitting(true);
    try {
      await createComment(target, { text: text.trim(), is_spoiler: spoiler });
      setText(""); setSpoiler(false); await reload();
    } catch { setError(l("Комментарий не отправлен. Попробуйте ещё раз.", "The comment was not posted. Try again.")); }
    finally { setSubmitting(false); }
  };

  const headingId = `comments-${target.type}-${target.id}${tone === "panel" ? "-panel" : ""}`;

  return (
    // The panel instance is a second copy of the same thread on the same
    // screen, so the anchor and the heading id stay with the one in the page:
    // `#chapter-comments` is a real address readers and the login flow use.
    <section ref={sectionRef} id={target.type === "chapter" && tone !== "panel" ? "chapter-comments" : undefined} className={`${styles.section} ${tone === "reader" ? styles.reader : ""} ${tone === "panel" ? styles.panel : ""}`} aria-labelledby={headingId}>
      <div className={styles.headingRow}>
        <div><h2 id={headingId}>{l("Комментарии", "Comments")}</h2><p>{count ? l(`${count} ${ruMessages(count)} в обсуждении`, `${count} message${count === 1 ? "" : "s"} in this discussion`) : l("Начните обсуждение", "Start the discussion")}</p></div>
        <div className={styles.sort} role="group" aria-label={l("Сортировка комментариев", "Comment sorting")}>
          {(["newest", "popular"] as const).map((value) => <button key={value} type="button" aria-pressed={sort === value} onClick={() => setSort(value)}>{value === "newest" ? l("Новые", "Newest") : l("Популярные", "Popular")}</button>)}
        </div>
      </div>

      <form onSubmit={submit} className={styles.composer}>
        <EmojiTextarea value={text} onFocus={() => requireAuth()} onChange={setText} locale={locale} maxLength={4000} rows={4} placeholder={l("Поделитесь впечатлением…", "Share your thoughts…")} ariaLabel={l("Новый комментарий", "New comment")} />
        <div className={styles.composerBar}>
          <label><input type="checkbox" checked={spoiler} onChange={(event) => setSpoiler(event.target.checked)} /><EyeOff aria-hidden />{l("Содержит спойлер", "Contains spoilers")}</label>
          <button type="submit" disabled={submitting || !text.trim()}>{submitting ? l("Отправляем…", "Posting…") : l("Отправить", "Post")}<Send aria-hidden /></button>
        </div>
      </form>

      {error && <p className={styles.error} role="alert">{error}</p>}
      {loading ? <div className={styles.loading} aria-label={l("Загрузка комментариев", "Loading comments")}><span /><span /><span /></div>
        : comments.length ? <div className={styles.thread}>{comments.map((comment) => <CommentItem key={comment.id} comment={comment} target={target} currentUserId={user?.id ?? null} requireAuth={requireAuth} reload={reload} l={l} />)}</div>
        : <div className={styles.empty}><MessageCircle aria-hidden /><p>{l("Здесь пока тихо", "It’s quiet here")}</p><span>{l("Оставьте первый комментарий к этой истории.", "Leave the first comment on this story.")}</span></div>}
      <AuthPrompt open={authOpen} onOpenChange={setAuthOpen} l={l} anchor={target.type === "chapter" ? "chapter-comments" : undefined} />
    </section>
  );
}

function CommentItem({ comment, target, currentUserId, requireAuth, reload, l, nested = false }: { comment: Comment; target: CommentTarget; currentUserId: number | null; requireAuth: () => boolean; reload: () => Promise<void>; l: (ru: string, en: string) => string; nested?: boolean }) {
  const locale = useUiLocale((state) => state.locale);
  const [replying, setReplying] = useState(false);
  const [editing, setEditing] = useState(false);
  const [revealed, setRevealed] = useState(false);
  const [draft, setDraft] = useState(comment.text);
  const [reply, setReply] = useState("");
  const [replySpoiler, setReplySpoiler] = useState(false);
  const mine = currentUserId === comment.user_id;
  const mutate = async (action: () => Promise<unknown>) => { await action(); await reload(); };
  const react = () => async (value: 1 | -1) => {
    if (!requireAuth()) return;
    await mutate(() => comment.my_reaction === value ? removeCommentReaction(comment.id) : reactToComment(comment.id, value));
  };
  const save = async () => { if (draft.trim()) { await mutate(() => editComment(comment.id, { text: draft.trim(), is_spoiler: comment.is_spoiler })); setEditing(false); } };
  const sendReply = async (event: React.FormEvent) => { event.preventDefault(); if (!requireAuth() || !reply.trim()) return; await mutate(() => createComment(target, { text: reply.trim(), parent_id: comment.id, is_spoiler: replySpoiler })); setReply(""); setReplying(false); setReplySpoiler(false); };

  return <article className={`${styles.comment} ${nested ? styles.reply : ""}`}>
    <header><span className={styles.avatar} aria-hidden>{comment.username.slice(0, 1).toUpperCase()}{comment.avatar && <img key={comment.avatar} src={comment.avatar} alt="" onError={(event) => { event.currentTarget.style.display = "none"; }} />}</span><div><strong>{comment.username}</strong><time dateTime={comment.created_at}>{new Intl.DateTimeFormat(undefined, { dateStyle: "medium", timeStyle: "short" }).format(new Date(comment.created_at))}</time></div></header>
    {comment.is_deleted ? <p className={styles.deleted}>{l("Комментарий удалён", "Comment deleted")}</p>
      : editing ? <div className={styles.editor}><EmojiTextarea value={draft} onChange={setDraft} locale={locale} rows={3} maxLength={4000} /><div><button type="button" onClick={() => { setEditing(false); setDraft(comment.text); }}>{l("Отмена", "Cancel")}</button><button type="button" onClick={save}>{l("Сохранить", "Save")}</button></div></div>
      : comment.is_spoiler && !revealed ? <button type="button" className={styles.spoiler} onClick={() => setRevealed(true)}><Eye aria-hidden /><span><strong>{l("Спойлер скрыт", "Spoiler hidden")}</strong>{l("Нажмите, чтобы показать", "Click to reveal")}</span></button>
      : <p className={styles.body}>{comment.text}{comment.edited_at && <small>{l("изменено", "edited")}</small>}</p>}
    {!comment.is_deleted && <div className={styles.actions}>
      <button type="button" aria-pressed={comment.my_reaction === 1} onClick={() => void react()(1)} style={{ color: "#74bf7f" }}><ThumbsUp aria-hidden />{comment.likes_count}</button>
      <button type="button" aria-pressed={comment.my_reaction === -1} onClick={() => void react()(-1)}><ThumbsDown aria-hidden />{comment.dislikes_count}</button>
      {!nested && <button type="button" onClick={() => { if (requireAuth()) setReplying(!replying); }}>{l("Ответить", "Reply")}<ChevronDown aria-hidden /></button>}
      {mine && <><button type="button" onClick={() => setEditing(true)}><Pencil aria-hidden />{l("Изменить", "Edit")}</button><button type="button" onClick={() => void mutate(() => deleteComment(comment.id))}><Trash2 aria-hidden />{l("Удалить", "Delete")}</button></>}
    </div>}
    {replying && <form className={styles.replyComposer} onSubmit={sendReply}><EmojiTextarea autoFocus value={reply} onChange={setReply} locale={locale} rows={3} maxLength={4000} placeholder={l(`Ответить ${comment.username}`, `Reply to ${comment.username}`)} ariaLabel={l(`Ответить ${comment.username}`, `Reply to ${comment.username}`)} /><div><label><input type="checkbox" checked={replySpoiler} onChange={(event) => setReplySpoiler(event.target.checked)} />{l("Спойлер", "Spoiler")}</label><button type="button" onClick={() => setReplying(false)}>{l("Отмена", "Cancel")}</button><button type="submit" disabled={!reply.trim()}>{l("Ответить", "Reply")}</button></div></form>}
    {!!comment.replies.length && <div className={styles.replies}>{comment.replies.map((item) => <CommentItem key={item.id} comment={item} target={target} currentUserId={currentUserId} requireAuth={requireAuth} reload={reload} l={l} nested />)}</div>}
  </article>;
}

function AuthPrompt({ open, onOpenChange, l, anchor }: { open: boolean; onOpenChange: (open: boolean) => void; l: (ru: string, en: string) => string; anchor?: string }) {
  const pathname = usePathname();
  const next = encodeURIComponent(`${pathname || "/"}${anchor ? `#${anchor}` : ""}`);
  return <Dialog.Root open={open} onOpenChange={onOpenChange}><Dialog.Portal><Dialog.Overlay className={styles.overlay} /><Dialog.Content className={styles.dialog}><Dialog.Close className={styles.close} aria-label={l("Закрыть", "Close")}><X /></Dialog.Close><Dialog.Title>{l("Присоединяйтесь к обсуждению", "Join the discussion")}</Dialog.Title><Dialog.Description>{l("Войдите или создайте аккаунт, чтобы комментировать, отвечать и оценивать сообщения.", "Sign in or create an account to comment, reply and rate messages.")}</Dialog.Description><div><Link href={`/login?next=${next}`}>{l("Войти", "Sign in")}</Link><Link href={`/login?mode=register&next=${next}`}>{l("Создать аккаунт", "Create account")}</Link></div></Dialog.Content></Dialog.Portal></Dialog.Root>;
}
