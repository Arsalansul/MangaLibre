"use client";
import { useMutation, useQuery, useQueryClient } from "react-query";
import { equipAvatarFrame, fetchAvatarFrames, purchaseAvatarFrame } from "@/lib/api";
import { localize, useUiLocale } from "@/stores/ui-locale";
import { useAuth } from "@/lib/auth";
import { FramedAvatar } from "./framed-avatar";
import styles from "./avatar-frame-shop.module.css";

export function AvatarFrameShop() {
  const locale = useUiLocale((state) => state.locale), l = (ru:string,en:string)=>localize(locale,ru,en), client=useQueryClient();
  const { user, setUser } = useAuth();
  const query=useQuery(["avatar-frames"],fetchAvatarFrames);
  const previewAvatar=user?.avatar, previewFallback=user?.username?.slice(0,1).toUpperCase()||"А";
  const update=(data:Awaited<ReturnType<typeof fetchAvatarFrames>>)=>{client.setQueryData(["avatar-frames"],data);client.invalidateQueries(["libra-wallet"]);client.invalidateQueries("me");if(user)setUser({...user,active_avatar_frame:data.active_frame});};
  const buy=useMutation(purchaseAvatarFrame,{onSuccess:update}), equip=useMutation(equipAvatarFrame,{onSuccess:update}), busy=buy.isLoading||equip.isLoading;
  return <section className={styles.shop} aria-labelledby="frame-shop-title"><div className={styles.heading}><div><span>{l("Переплётная","The Bindery")}</span><h2 id="frame-shop-title">{l("Рамки аватара","Avatar frames")}</h2></div><p>{l("Покупка остаётся навсегда. Менять рамку можно бесплатно.","Purchases stay forever. Switching frames is free.")}</p></div>
    {query.isLoading?<p className={styles.state}>{l("Открываем каталог…","Opening the catalogue…")}</p>:query.isError||!query.data?<button className="btn btn-secondary" onClick={()=>query.refetch()}>{l("Повторить загрузку","Try again")}</button>:<><div className={styles.balance}>{l("Доступно","Available")}: <strong>{query.data.balance}</strong> {l("Либр","Libra")}</div><div className={styles.grid}>
      <article><FramedAvatar src={previewAvatar} fallback={previewFallback}/><div><h3>{l("Без рамки","No frame")}</h3><p>{l("Чистый аватар без оформления.","A clean avatar without decoration.")}</p></div><button className="btn btn-secondary" disabled={busy||query.data.active_frame===null} onClick={()=>equip.mutate(null)}>{query.data.active_frame===null?l("Выбрана","Selected"):l("Надеть","Equip")}</button></article>
      {query.data.items.map(item=><article key={item.slug} data-frame-card={item.slug}><FramedAvatar src={previewAvatar} fallback={previewFallback} frame={item.slug}/><div><span className={styles.rarity} data-rarity={item.rarity}>{l({common:"Обычная",rare:"Редкая",epic:"Эпическая",legendary:"Легендарная"}[item.rarity],{common:"Common",rare:"Rare",epic:"Epic",legendary:"Legendary"}[item.rarity])}</span><h3>{locale==="ru"?item.name_ru:item.name_en}</h3><p>{locale==="ru"?item.description_ru:item.description_en}</p></div>{item.active?<button className="btn btn-secondary" disabled>{l("Выбрана","Selected")}</button>:item.owned?<button className="btn btn-secondary" disabled={busy} onClick={()=>equip.mutate(item.slug)}>{l("Надеть","Equip")}</button>:<button className="btn btn-primary" disabled={busy||query.data.balance<item.price} onClick={()=>buy.mutate(item.slug)}>{query.data.balance<item.price?l(`Нужно ${item.price} Либр`,`Requires ${item.price} Libra`):l(`Купить за ${item.price}`,`Buy for ${item.price}`)}</button>}</article>)}
    </div>{(buy.isError||equip.isError)&&<p className={styles.error} role="alert">{l("Не удалось выполнить действие. Баланс не изменён.","The action failed. Your balance was not changed.")}</p>}</>}</section>;
}
