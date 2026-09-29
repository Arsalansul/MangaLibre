"use client";

import { useMemo, useRef, useState } from "react";
import { Heart, Pencil, Star, Trash2 } from "lucide-react";
import { useMutation, useQuery, useQueryClient } from "react-query";
import { createReview, deleteReview, fetchReviews, fetchUserRating, toggleReviewLike, updateReview } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import { AuthPromptDialog } from "@/components/auth-prompt-dialog";
import { EmojiTextarea } from "@/components/emoji-textarea";
import { TitleRating } from "@/components/title-rating";
import { localize, useUiLocale } from "@/stores/ui-locale";
import type { Review } from "@/types/types";

export function ReviewsSection({ titleId, initialAverage, initialVotes }: { titleId: number; initialAverage: number; initialVotes: number }) {
  const { isAuthenticated, user } = useAuth();
  const locale = useUiLocale((state) => state.locale); const l = (ru: string, en: string) => localize(locale, ru, en);
  const client = useQueryClient();
  const [authOpen, setAuthOpen] = useState(false); const [editing, setEditing] = useState(false);
  const { data: reviews = [] } = useQuery(["reviews", titleId], () => fetchReviews(titleId), { staleTime: 30_000 });
  const { data: rating } = useQuery(["user-rating", titleId], () => fetchUserRating(titleId), { enabled: isAuthenticated });
  const own = useMemo(() => reviews.find((review) => review.user_id === user?.id), [reviews, user?.id]);
  const refresh = () => client.invalidateQueries(["reviews", titleId]);
  const remove = useMutation((id: number) => deleteReview(id), { onSuccess: refresh });
  const like = useMutation((id: number) => toggleReviewLike(id), { onSuccess: refresh });
  const begin = () => { if (!isAuthenticated) setAuthOpen(true); else if (rating?.score) setEditing(true); };
  return <section>
    <div className="mb-5 flex items-center justify-between gap-4"><div><h2 className="text-xl font-semibold">{l("Отзывы читателей", "Reader reviews")}</h2><p className="mt-1 text-sm text-muted-foreground">{l("Отзыв публикуется вместе с вашей оценкой.", "Your review is published with your rating.")}</p></div>{!own && rating?.score && <button className="btn btn-primary" onClick={begin}>{l("Написать отзыв", "Write a review")}</button>}</div>
    {!own && isAuthenticated && !rating?.score && <div className="mb-6 border border-border bg-card/40 p-5"><p className="mb-3 text-sm text-muted-foreground">{l("Сначала поставьте оценку — после сохранения откроется форма отзыва.", "Rate the title first; the review form will open after saving.")}</p><TitleRating titleId={titleId} initialAverage={initialAverage} initialVotes={initialVotes} actionLabel={l("Оценить и написать отзыв", "Rate and write a review")} onRated={() => setEditing(true)} /></div>}
    {(editing || own) && <ReviewEditor titleId={titleId} review={own} open={editing} onOpenChange={setEditing} onSaved={refresh} />}
    <div className="space-y-3">{reviews.map((review) => <ReviewCard key={review.id} review={review} own={review.user_id === user?.id} onEdit={() => setEditing(true)} onDelete={() => remove.mutate(review.id)} onLike={() => isAuthenticated ? like.mutate(review.id) : setAuthOpen(true)} />)}{!reviews.length && <p className="border border-dashed border-border p-8 text-center text-sm text-muted-foreground">{l("Отзывов пока нет.", "No reviews yet.")}</p>}</div>
    <AuthPromptDialog open={authOpen} onOpenChange={setAuthOpen} returnTo={`/title/${titleId}?tab=reviews`} />
  </section>;
}

function ReviewEditor({ titleId, review, open, onOpenChange, onSaved }: { titleId: number; review?: Review; open: boolean; onOpenChange: (v: boolean) => void; onSaved: () => void }) {
  const locale = useUiLocale((s) => s.locale); const l = (ru: string, en: string) => localize(locale, ru, en);
  const [heading, setHeading] = useState(review?.heading ?? ""); const [body, setBody] = useState(review?.body ?? ""); const [spoiler, setSpoiler] = useState(review?.is_spoiler ?? false);
  const bodyRef = useRef<HTMLTextAreaElement>(null);
  const wrapSpoiler = () => {
    const element = bodyRef.current; if (!element) return;
    const start = element.selectionStart; const end = element.selectionEnd;
    const selected = body.slice(start, end) || l("текст спойлера", "spoiler text");
    const next = `${body.slice(0, start)}||${selected}||${body.slice(end)}`;
    setBody(next);
    requestAnimationFrame(() => { element.focus(); element.setSelectionRange(start + 2, start + 2 + selected.length); });
  };
  const mutation = useMutation(() => review ? updateReview(review.id, { heading: heading || null, body, is_spoiler: spoiler }) : createReview(titleId, { heading: heading || null, body, is_spoiler: spoiler }), { onSuccess: () => { onSaved(); onOpenChange(false); } });
  if (!open) return null;
  return <form className="mb-6 space-y-3 border border-primary/30 bg-card p-4" onSubmit={(e) => { e.preventDefault(); mutation.mutate(); }}><input className="input w-full" value={heading} onChange={(e) => setHeading(e.target.value)} maxLength={160} placeholder={l("Заголовок (необязательно)", "Heading (optional)")} /><div><div className="mb-2 flex items-center justify-between gap-3"><button type="button" className="text-sm text-primary hover:underline" onClick={wrapSpoiler}>{l("Скрыть выделенное как спойлер", "Mark selection as spoiler")}</button><span className="text-xs tabular-nums text-muted-foreground">{body.length}/10000</span></div><EmojiTextarea textareaRef={bodyRef} className="input min-h-36 w-full resize-y" value={body} onChange={setBody} locale={locale} minLength={100} maxLength={10000} required placeholder={l("Расскажите, чем произведение вас зацепило… минимум 100 символов", "Share what worked for you… at least 100 characters")} ariaLabel={l("Текст отзыва", "Review text")} /></div><label className="flex items-center gap-2 text-sm"><input type="checkbox" checked={spoiler} onChange={(e) => setSpoiler(e.target.checked)} />{l("Скрыть весь отзыв как спойлер", "Hide the entire review as a spoiler")}</label><div className="flex gap-2"><button className="btn btn-primary" disabled={mutation.isLoading || body.trim().length < 100}>{l("Опубликовать", "Publish")}</button><button type="button" className="btn" onClick={() => onOpenChange(false)}>{l("Отмена", "Cancel")}</button></div></form>;
}

function ReviewCard({ review, own, onEdit, onDelete, onLike }: { review: Review; own: boolean; onEdit: () => void; onDelete: () => void; onLike: () => void }) {
  const locale = useUiLocale((s) => s.locale); const l = (ru: string, en: string) => localize(locale, ru, en); const [revealed, setRevealed] = useState(!review.is_spoiler);
  return <article className="border border-border bg-card/40 p-4"><header className="mb-3 flex items-start justify-between gap-3"><div><strong>{review.username}</strong><span className="ml-3 inline-flex items-center gap-1 text-[#e8c45f]"><Star className="h-4 w-4 fill-current" />{review.rating}/10</span></div>{own && <div className="flex gap-1"><button className="p-1.5 text-muted-foreground hover:text-foreground" onClick={onEdit} aria-label={l("Редактировать", "Edit")}><Pencil className="h-4 w-4" /></button><button className="p-1.5 text-muted-foreground hover:text-red-300" onClick={onDelete} aria-label={l("Удалить", "Delete")}><Trash2 className="h-4 w-4" /></button></div>}</header>{review.heading && <h3 className="mb-2 font-semibold">{review.heading}</h3>}{revealed ? <SpoilerText text={review.body} revealLabel={l("Показать спойлер", "Reveal spoiler")} /> : <button className="w-full border border-dashed border-border p-5 text-sm text-primary" onClick={() => setRevealed(true)}>{l("Показать отзыв со спойлерами", "Reveal spoiler review")}</button>}{!own && <button className={`mt-4 inline-flex items-center gap-1.5 text-sm ${review.liked_by_me ? "text-green-400" : "text-muted-foreground"}`} onClick={onLike}><Heart className={`h-4 w-4 ${review.liked_by_me ? "fill-current" : ""}`} />{review.likes_count}</button>}</article>;
}

function SpoilerText({ text, revealLabel }: { text: string; revealLabel: string }) {
  const parts = text.split(/(\|\|[^|]+\|\|)/g);
  return <p className="whitespace-pre-wrap text-sm leading-6 text-muted-foreground">{parts.map((part, index) => part.startsWith("||") && part.endsWith("||") ? <InlineSpoiler key={index} text={part.slice(2, -2)} label={revealLabel} /> : part)}</p>;
}

function InlineSpoiler({ text, label }: { text: string; label: string }) {
  const [open, setOpen] = useState(false);
  return open ? <span className="rounded bg-muted px-1 text-foreground">{text}</span> : <button type="button" className="rounded bg-foreground px-2 text-transparent hover:bg-foreground/80 focus-visible:outline focus-visible:outline-2 focus-visible:outline-primary" aria-label={label} onClick={() => setOpen(true)}>{text}</button>;
}
