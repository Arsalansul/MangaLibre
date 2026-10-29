"use client";

import { FormEvent, useEffect, useMemo, useState } from "react";
import { AxiosError } from "axios";
import { useRouter } from "next/navigation";
import { Gem, Plus } from "lucide-react";
import { useMutation, useQuery, useQueryClient } from "react-query";
import { Header } from "@/components/header";
import { createAdminLibraPackage, fetchAdminLibraPackages, fetchMe, updateAdminLibraPackage } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { AdminLibraPackage, AdminLibraPackageCreate, AdminLibraPackageUpdate } from "@/types/types";
import styles from "./libra-packages.module.css";

type Draft = Omit<AdminLibraPackageUpdate, "version">;
const EMPTY: AdminLibraPackageCreate = { slug: "", name_ru: "", name_en: "", libra_amount: 300, price_kopecks: 9900, sort_order: 0 };
const draftOf = (item: AdminLibraPackage): Draft => ({ name_ru:item.name_ru, name_en:item.name_en, libra_amount:item.libra_amount, price_kopecks:item.price_kopecks, is_active:item.is_active, sort_order:item.sort_order });
const money = (kopecks: number) => new Intl.NumberFormat("ru-RU", { style:"currency", currency:"RUB", maximumFractionDigits:2 }).format(kopecks / 100);
const errorText = (error: unknown) => {
  const response = (error as AxiosError<{ detail?: string }>).response;
  if (response?.status === 409) return response.data?.detail ?? "Пакет уже изменён другим администратором. Обновите список.";
  return response?.data?.detail ?? "Не удалось сохранить пакет.";
};

export default function AdminLibraPackagesPage() {
  const router = useRouter(), client = useQueryClient();
  const { user, isAuthenticated, loadFromStorage, setUser } = useAuth();
  const [authReady,setAuthReady]=useState(false), [selected,setSelected]=useState<string|null>(null), [draft,setDraft]=useState<Draft|null>(null);
  const [creating,setCreating]=useState(false), [createDraft,setCreateDraft]=useState(EMPTY), [notice,setNotice]=useState("");
  useEffect(()=>{loadFromStorage();setAuthReady(true);},[loadFromStorage]);
  useEffect(()=>{if(authReady&&!isAuthenticated)router.replace("/login?next=%2Fadmin%2Flibra-packages");},[authReady,isAuthenticated,router]);
  useEffect(()=>{if(user&&!user.is_admin)router.replace("/");},[router,user]);
  useEffect(()=>{if(!isAuthenticated||user)return;void fetchMe().then(setUser).catch(()=>router.replace("/login?next=%2Fadmin%2Flibra-packages"));},[isAuthenticated,router,setUser,user]);
  const packages=useQuery(["admin-libra-packages"],fetchAdminLibraPackages,{enabled:Boolean(user?.is_admin),retry:false});
  const current=useMemo(()=>packages.data?.find(item=>item.slug===selected)??null,[packages.data,selected]);
  useEffect(()=>{if(!selected&&packages.data?.length)setSelected(packages.data[0].slug);},[packages.data,selected]);
  useEffect(()=>{if(current)setDraft(draftOf(current));},[current]);
  const dirty=Boolean(current&&draft&&JSON.stringify(draft)!==JSON.stringify(draftOf(current)));
  useEffect(()=>{const stop=(event:BeforeUnloadEvent)=>{if(dirty)event.preventDefault();};addEventListener("beforeunload",stop);return()=>removeEventListener("beforeunload",stop);},[dirty]);
  const save=useMutation(()=>updateAdminLibraPackage(current!.slug,{...draft!,version:current!.version}),{onSuccess:(updated)=>{client.setQueryData<AdminLibraPackage[]>(["admin-libra-packages"],old=>(old??[]).map(item=>item.slug===updated.slug?updated:item));client.invalidateQueries(["libra-shop"]);setDraft(draftOf(updated));setNotice("Пакет сохранён.");},onError:()=>setNotice("")});
  const create=useMutation(()=>createAdminLibraPackage(createDraft),{onSuccess:(created)=>{client.setQueryData<AdminLibraPackage[]>(["admin-libra-packages"],old=>[...(old??[]),created].sort((a,b)=>a.sort_order-b.sort_order||a.slug.localeCompare(b.slug)));client.invalidateQueries(["libra-shop"]);setCreating(false);setCreateDraft(EMPTY);setSelected(created.slug);setNotice("Пакет создан.");}});
  const set=<K extends keyof Draft>(key:K,value:Draft[K])=>setDraft(old=>old?{...old,[key]:value}:old);
  const choose=(slug:string)=>{if(dirty&&!window.confirm("Изменения не сохранены. Перейти к другому пакету?"))return;setSelected(slug);setNotice("");};
  const submit=(event:FormEvent)=>{event.preventDefault();if(!current||!draft)return;const changes=[];if(current.price_kopecks!==draft.price_kopecks)changes.push(`цена: ${money(current.price_kopecks)} → ${money(draft.price_kopecks)}`);if(current.libra_amount!==draft.libra_amount)changes.push(`Либры: ${current.libra_amount} → ${draft.libra_amount}`);if(current.is_active!==draft.is_active)changes.push(draft.is_active?"пакет появится в магазине":"пакет будет скрыт из магазина");if(changes.length&&!window.confirm(`Подтвердите изменения для «${current.name_ru}»:\n\n${changes.join("\n") }\n\nУже созданные платежи не изменятся.`))return;save.mutate();};
  if(!isAuthenticated||!user)return <main className={styles.state}>Проверяем доступ…</main>;
  if(!user.is_admin)return null;
  return <div className="min-h-screen"><Header/><main className={styles.page}>
    <header className={styles.heading}><div><span>Администрирование · Оплата</span><h1>Пакеты Либр</h1><p>Управляйте предложениями для новых покупок. Старые платежи хранят собственный снимок цены.</p></div><div><button className="btn btn-primary" onClick={()=>setCreating(true)}><Plus aria-hidden/>Добавить пакет</button><Gem aria-hidden/></div></header>
    {creating&&<form className={styles.create} onSubmit={event=>{event.preventDefault();create.mutate();}}><div><span>Новая позиция</span><h2>Создать скрытый пакет</h2><p>Сначала проверьте карточку, затем отдельно включите её в магазине.</p></div><div className={styles.formGrid}><label>Slug<input required pattern="[a-z0-9][a-z0-9-]{0,47}" maxLength={48} value={createDraft.slug} onChange={e=>setCreateDraft({...createDraft,slug:e.target.value.toLowerCase()})}/><small>Латиница, цифры и дефис. После создания не меняется.</small></label><label>Название<input required maxLength={120} value={createDraft.name_ru} onChange={e=>setCreateDraft({...createDraft,name_ru:e.target.value})}/></label><label>Name<input required maxLength={120} value={createDraft.name_en} onChange={e=>setCreateDraft({...createDraft,name_en:e.target.value})}/></label><label>Количество Либр<input required type="number" min={1} max={10000000} value={createDraft.libra_amount} onChange={e=>setCreateDraft({...createDraft,libra_amount:Number(e.target.value)})}/></label><label>Цена, ₽<input required type="number" min="0.01" max="10000000" step="0.01" value={createDraft.price_kopecks/100} onChange={e=>setCreateDraft({...createDraft,price_kopecks:Math.round(Number(e.target.value)*100)})}/></label><label>Порядок<input required type="number" min={-100000} max={100000} value={createDraft.sort_order} onChange={e=>setCreateDraft({...createDraft,sort_order:Number(e.target.value)})}/></label></div><div className={styles.createActions}><button type="button" className="btn btn-secondary" onClick={()=>setCreating(false)}>Отмена</button><button className="btn btn-primary" disabled={create.isLoading}>{create.isLoading?"Создаём…":"Создать черновик"}</button>{create.isError&&<p role="alert">{errorText(create.error)}</p>}</div></form>}
    {packages.isLoading?<div className={styles.state}>Загружаем пакеты…</div>:packages.isError||!packages.data?<div className={styles.state}><p>Не удалось загрузить пакеты.</p><button onClick={()=>packages.refetch()}>Повторить</button></div>:<div className={styles.workspace}>
      <nav className={styles.catalog} aria-label="Пакеты Либр"><div className={styles.catalogHead}><span>Позиции</span><small>{packages.data.length}</small></div>{!packages.data.length?<p>Пакетов пока нет.</p>:<ul>{packages.data.map(item=><li key={item.slug}><button type="button" aria-current={selected===item.slug?"page":undefined} onClick={()=>choose(item.slug)}><span><strong>{item.name_ru}</strong><small>{item.libra_amount.toLocaleString("ru-RU")} Либр · {money(item.price_kopecks)}</small></span><em data-active={item.is_active}>{item.is_active?"В магазине":"Скрыт"}</em></button></li>)}</ul>}</nav>
      {!current||!draft?<section className={styles.empty}>Выберите пакет.</section>:<form className={styles.editor} onSubmit={submit}><div className={styles.editorHead}><div><small>{current.slug} · версия {current.version}</small><h2>{draft.name_ru}</h2></div><button className="btn btn-primary" disabled={!dirty||save.isLoading}>{save.isLoading?"Сохраняем…":"Сохранить"}</button></div><div className={styles.editorBody}><div className={styles.fields}><fieldset><legend>Карточка</legend><label>Название<input required maxLength={120} value={draft.name_ru} onChange={e=>set("name_ru",e.target.value)}/></label><label>Name<input required maxLength={120} value={draft.name_en} onChange={e=>set("name_en",e.target.value)}/></label></fieldset><fieldset><legend>Предложение</legend><label>Количество Либр<input required type="number" min={1} max={10000000} value={draft.libra_amount} onChange={e=>set("libra_amount",Number(e.target.value))}/></label><label>Цена, ₽<input required type="number" min="0.01" max="10000000" step="0.01" value={draft.price_kopecks/100} onChange={e=>set("price_kopecks",Math.round(Number(e.target.value)*100))}/></label><label>Порядок<input required type="number" min={-100000} max={100000} value={draft.sort_order} onChange={e=>set("sort_order",Number(e.target.value))}/></label><label className={styles.toggle}><input type="checkbox" checked={draft.is_active} onChange={e=>set("is_active",e.target.checked)}/><span><strong>Показывать в магазине</strong><small>Отключение не затрагивает старые и ожидающие платежи.</small></span></label></fieldset></div><aside className={styles.preview}><span>Как увидит читатель</span><article><small>ПАКЕТ ЛИБР</small><h3>{draft.name_ru||"Название пакета"}</h3><strong>{draft.libra_amount.toLocaleString("ru-RU")} <em>Либр</em></strong><dl><dt>Стоимость</dt><dd>{money(draft.price_kopecks)}</dd></dl><button type="button" disabled>Купить</button></article><p>Изменения применятся только к новым покупкам.</p></aside></div><div className={styles.actions}><button type="button" className="btn btn-secondary" disabled={!dirty||save.isLoading} onClick={()=>setDraft(draftOf(current))}>Отменить</button>{notice&&<p role="status">{notice}</p>}{save.isError&&<p className={styles.error} role="alert">{errorText(save.error)}</p>}</div></form>}
    </div>}
  </main></div>;
}
