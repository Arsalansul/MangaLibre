"use client";

import { FormEvent, useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { Frame } from "lucide-react";
import { useMutation, useQuery, useQueryClient } from "react-query";
import { Header } from "@/components/header";
import { FramedAvatar } from "@/components/framed-avatar";
import { createAdminAvatarFrame, fetchAdminAvatarFrameRenderers, fetchAdminAvatarFrames, fetchMe, updateAdminAvatarFrame } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type { AdminAvatarFrame, AdminAvatarFrameCreate } from "@/types/types";
import styles from "./avatar-frames.module.css";

type Draft = Omit<AdminAvatarFrame, "slug" | "render_key" | "render_version" | "asset_hash">;
const draftOf = ({ slug: _slug, render_key: _renderKey, render_version: _renderVersion, asset_hash: _assetHash, ...frame }: AdminAvatarFrame): Draft => frame;
const emptyCreate: AdminAvatarFrameCreate = { render_key:"", name_ru:"", name_en:"", description_ru:"", description_en:"", price:0, rarity:"common", sort_order:0 };

export default function AdminAvatarFramesPage() {
  const router = useRouter(), client = useQueryClient();
  const { user, isAuthenticated, loadFromStorage, setUser } = useAuth();
  const [authReady, setAuthReady] = useState(false), [selected, setSelected] = useState<string | null>(null);
  const [draft, setDraft] = useState<Draft | null>(null), [saved, setSaved] = useState(false);
  const [creating,setCreating]=useState(false), [createDraft,setCreateDraft]=useState<AdminAvatarFrameCreate>(emptyCreate);
  useEffect(() => { loadFromStorage(); setAuthReady(true); }, [loadFromStorage]);
  useEffect(() => { if (authReady && !isAuthenticated) router.replace("/login?next=%2Fadmin%2Favatar-frames"); }, [authReady, isAuthenticated, router]);
  useEffect(() => { if (user && !user.is_admin) router.replace("/"); }, [router, user]);
  useEffect(() => { if (!isAuthenticated || user) return; void fetchMe().then(setUser).catch(() => router.replace("/login?next=%2Fadmin%2Favatar-frames")); }, [isAuthenticated, router, setUser, user]);

  const frames = useQuery(["admin-avatar-frames"], fetchAdminAvatarFrames, { enabled: Boolean(user?.is_admin), retry: false });
  const renderers = useQuery(["admin-avatar-frame-renderers"], fetchAdminAvatarFrameRenderers, { enabled: Boolean(user?.is_admin), retry: false });
  const availableRenderers=(renderers.data??[]).filter((item)=>!item.registered);
  const current = useMemo(() => frames.data?.find((item) => item.slug === selected) ?? null, [frames.data, selected]);
  useEffect(() => { if (!selected && frames.data?.length) setSelected(frames.data[0].slug); }, [frames.data, selected]);
  useEffect(() => { if (current) setDraft(draftOf(current)); }, [current]);
  const dirty = Boolean(current && draft && JSON.stringify(draft) !== JSON.stringify(draftOf(current)));
  useEffect(() => { const stop = (event: BeforeUnloadEvent) => { if (dirty) event.preventDefault(); }; addEventListener("beforeunload", stop); return () => removeEventListener("beforeunload", stop); }, [dirty]);

  const save = useMutation(() => updateAdminAvatarFrame(selected!, draft!), { onSuccess: (updated) => {
    client.setQueryData<AdminAvatarFrame[]>(["admin-avatar-frames"], (old) => (old ?? [updated]).map((item) => item.slug === updated.slug ? updated : item));
    client.invalidateQueries(["avatar-frames"]); setDraft(draftOf(updated)); setSaved(true); setTimeout(() => setSaved(false), 2500);
  }});
  const create = useMutation(() => createAdminAvatarFrame(createDraft), { onSuccess: (created) => {
    client.setQueryData<AdminAvatarFrame[]>(["admin-avatar-frames"], (old) => [...(old??[]),created].sort((a,b)=>a.sort_order-b.sort_order||a.slug.localeCompare(b.slug)));
    client.invalidateQueries(["admin-avatar-frame-renderers"]); setCreating(false); setCreateDraft(emptyCreate); setSelected(created.slug);
  }});
  const choose = (slug: string) => { if (dirty && !window.confirm("Изменения не сохранены. Перейти к другой рамке?")) return; setSelected(slug); setSaved(false); };
  const set = <K extends keyof Draft>(key: K, value: Draft[K]) => setDraft((old) => old ? { ...old, [key]: value } : old);

  if (!isAuthenticated || !user) return <main className={styles.state}>Проверяем доступ…</main>;
  if (!user.is_admin) return null;
  return <div className="min-h-screen"><Header /><main className={styles.page}>
    <header className={styles.heading}><div><span>Администрирование · Магазин за Либры</span><h1>Каталог рамок</h1><p>Редактируйте витрину, цены и доступность рамок.</p></div><div className={styles.headingActions}><button className="btn btn-primary" type="button" disabled={!availableRenderers.length} onClick={()=>setCreating(true)}>Добавить рамку</button><Frame aria-hidden /></div></header>
    {creating && <form className={styles.createPanel} onSubmit={(event)=>{event.preventDefault();create.mutate();}}><div className={styles.createHead}><div><span>Новый товар</span><h2>Создать черновик рамки</h2><p>Доступны только рендереры, уже включённые в эту версию приложения.</p></div><button type="button" className="btn btn-secondary" onClick={()=>setCreating(false)}>Закрыть</button></div><div className={styles.createGrid}>
      <label>Рендерер<select required value={createDraft.render_key} onChange={(e)=>setCreateDraft({...createDraft,render_key:e.target.value})}><option value="">Выберите подготовленную рамку</option>{availableRenderers.map(item=><option key={item.key} value={item.key}>{item.key} · v{item.version} · {item.kind}</option>)}</select></label>
      <label>Название<input required maxLength={120} value={createDraft.name_ru} onChange={(e)=>setCreateDraft({...createDraft,name_ru:e.target.value})}/></label><label>Name<input required maxLength={120} value={createDraft.name_en} onChange={(e)=>setCreateDraft({...createDraft,name_en:e.target.value})}/></label>
      <label>Цена, Либр<input type="number" min={0} max={1000000} required value={createDraft.price} onChange={(e)=>setCreateDraft({...createDraft,price:Number(e.target.value)})}/></label><label>Редкость<select value={createDraft.rarity} onChange={(e)=>setCreateDraft({...createDraft,rarity:e.target.value as AdminAvatarFrameCreate["rarity"]})}><option value="common">Обычная</option><option value="rare">Редкая</option><option value="epic">Эпическая</option><option value="legendary">Легендарная</option></select></label><label>Порядок<input type="number" min={-100000} max={100000} value={createDraft.sort_order} onChange={(e)=>setCreateDraft({...createDraft,sort_order:Number(e.target.value)})}/></label>
    </div><div className={styles.createPreview}>{createDraft.render_key&&<FramedAvatar className={styles.createFrame} fallback="А" frame={createDraft.render_key}/>}<p>Новая рамка будет создана как черновик и не появится в магазине до отдельной активации.</p><button className="btn btn-primary" disabled={create.isLoading||!createDraft.render_key}>{create.isLoading?"Создаём…":"Создать черновик"}</button>{create.isError&&<span role="alert">Не удалось создать рамку.</span>}</div></form>}
    {frames.isLoading ? <div className={styles.state}>Загружаем каталог…</div> : frames.isError || !frames.data ? <div className={styles.state}><p>Каталог недоступен.</p><button onClick={() => frames.refetch()}>Повторить</button></div> : <div className={styles.workspace}>
      <nav className={styles.catalog} aria-label="Рамки аватара"><ul>{frames.data.map((item) => <li key={item.slug}><button type="button" aria-current={selected === item.slug ? "page" : undefined} onClick={() => choose(item.slug)}><FramedAvatar className={styles.thumb} fallback="А" frame={item.render_key} compact /><span><strong>{item.name_ru}</strong><small>{item.slug} · v{item.render_version} · {item.price} Либр</small></span><em data-status={item.status}>{({active:"Активна",draft:"Черновик",archived:"Архив"})[item.status]}</em></button></li>)}</ul></nav>
      {!current || !draft ? <section className={styles.empty}>Выберите рамку в каталоге.</section> : <form className={styles.editor} onSubmit={(event: FormEvent) => { event.preventDefault(); save.mutate(); }}>
        <div className={styles.editorHead}><div><small>{current.slug}</small><h2>{draft.name_ru}</h2></div><div>{dirty && <span>Есть изменения</span>}<button className="btn btn-primary" disabled={!dirty || save.isLoading || draft.price < 0}>{save.isLoading ? "Сохраняем…" : "Сохранить"}</button></div></div>
        <div className={styles.body}><div className={styles.fields}>
          <fieldset><legend>Русский</legend><label>Название<input value={draft.name_ru} maxLength={120} required onChange={(e) => set("name_ru", e.target.value)} /></label><label>Описание<textarea value={draft.description_ru} maxLength={1000} rows={3} onChange={(e) => set("description_ru", e.target.value)} /></label></fieldset>
          <fieldset><legend>English</legend><label>Name<input value={draft.name_en} maxLength={120} required onChange={(e) => set("name_en", e.target.value)} /></label><label>Description<textarea value={draft.description_en} maxLength={1000} rows={3} onChange={(e) => set("description_en", e.target.value)} /></label></fieldset>
          <fieldset className={styles.commerce}><legend>Продажа</legend><label>Цена, Либр<input type="number" min="0" max="1000000" required value={draft.price < 0 ? "" : draft.price} onChange={(e) => set("price", e.target.value === "" ? -1 : Number(e.target.value))} /></label><label>Редкость<select value={draft.rarity} onChange={(e) => set("rarity", e.target.value as Draft["rarity"])}><option value="common">Обычная</option><option value="rare">Редкая</option><option value="epic">Эпическая</option><option value="legendary">Легендарная</option></select></label><label>Статус<select value={draft.status} onChange={(e) => set("status", e.target.value as Draft["status"])}><option value="draft">Черновик</option><option value="active">Активна</option><option value="archived">Архив</option></select></label><label>Порядок<input type="number" min="-100000" max="100000" required value={draft.sort_order} onChange={(e) => set("sort_order", Number(e.target.value))} /></label></fieldset>
          {draft.status !== "active" && <p className={styles.warning}>Рамка исчезнет из продажи, но останется у владельцев.</p>}
        </div><aside className={styles.preview}><span>Предпросмотр рамки</span><FramedAvatar className={styles.previewFrame} fallback="А" frame={current.render_key} /><small>{current.render_key} · версия {current.render_version}. Эффекты включены; при системном снижении движения рамка будет статичной.</small></aside></div>
        <div className={styles.actions}><button type="button" className="btn btn-secondary" disabled={!dirty || save.isLoading} onClick={() => setDraft(draftOf(current))}>Отменить изменения</button><button className="btn btn-primary" disabled={!dirty || save.isLoading || draft.price < 0}>Сохранить рамку</button>{saved && <p role="status">Рамка сохранена.</p>}{save.isError && <p className={styles.error} role="alert">Не удалось сохранить рамку.</p>}</div>
      </form>}
    </div>}
  </main></div>;
}
