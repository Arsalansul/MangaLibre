"use client";
import { FormEvent, useState } from "react";
import { useRouter } from "next/navigation";
import { useMutation } from "react-query";
import { createCollection, updateCollection } from "@/lib/api";
import type { CollectionDetail, CollectionVisibility } from "@/types/types";
import { localize, useUiLocale } from "@/stores/ui-locale";
import styles from "./collections.module.css";
export function CollectionForm({ initial }: { initial?: CollectionDetail }) {
  const router = useRouter(), locale = useUiLocale(s => s.locale), l = (ru: string, en: string) => localize(locale, ru, en);
  const [name, setName] = useState(initial?.name ?? ""), [description, setDescription] = useState(initial?.description ?? "");
  const [visibility, setVisibility] = useState<CollectionVisibility>(initial?.visibility ?? "private");
  const mutation = useMutation(() => initial ? updateCollection(initial.slug, { name, description, visibility }) : createCollection({ name, description, visibility }), { onSuccess: c => router.push(`/collections/${c.slug}/edit`) });
  const submit = (event: FormEvent) => { event.preventDefault(); if (name.trim()) mutation.mutate(); };
  return <form className={styles.form} onSubmit={submit}>
    <div className={styles.field}><label htmlFor="collection-name">{l("Название", "Name")}</label><input id="collection-name" className={styles.input} value={name} onChange={e => setName(e.target.value)} maxLength={120} required /></div>
    <div className={styles.field}><label htmlFor="collection-description">{l("Описание", "Description")}</label><textarea id="collection-description" className={styles.textarea} value={description} onChange={e => setDescription(e.target.value)} maxLength={2000} /></div>
    <div className={styles.field}><label htmlFor="collection-visibility">{l("Видимость", "Visibility")}</label><select id="collection-visibility" className={styles.select} value={visibility} onChange={e => setVisibility(e.target.value as CollectionVisibility)} disabled={!initial}><option value="public">{l("Публичная", "Public")}</option><option value="unlisted">{l("По ссылке", "Unlisted")}</option><option value="private">{l("Приватная", "Private")}</option></select>{!initial && <small>{l("Черновик можно опубликовать после добавления первого тайтла.", "You can publish the draft after adding its first title.")}</small>}</div>
    <button className="btn btn-primary" disabled={mutation.isLoading || !name.trim()}>{mutation.isLoading ? l("Сохраняем…", "Saving…") : initial ? l("Сохранить", "Save changes") : l("Создать и наполнить", "Create and add titles")}</button>
    {mutation.isError && <p className={styles.error} role="alert">{l("Не удалось сохранить коллекцию.", "Could not save the collection.")}</p>}
  </form>;
}
