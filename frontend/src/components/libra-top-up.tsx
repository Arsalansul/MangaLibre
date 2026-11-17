"use client";
import Link from "next/link";
import { ArrowUpRight, ShieldCheck } from "lucide-react";
import { useMutation, useQuery } from "react-query";
import { createLibraPayment, fetchLibraShop } from "@/lib/api";
import { localize, useUiLocale } from "@/stores/ui-locale";
import styles from "./libra-top-up.module.css";

export function LibraTopUp({ isAuthenticated }: { isAuthenticated: boolean }) {
  const locale = useUiLocale((state) => state.locale);
  const l = (ru: string, en: string) => localize(locale, ru, en);
  const shop = useQuery(["libra-shop"], fetchLibraShop);
  const checkout = useMutation(createLibraPayment, { onSuccess: ({ payment_url }) => window.location.assign(payment_url) });
  const price = (kopecks: number) => new Intl.NumberFormat(locale === "ru" ? "ru-RU" : "en-US", { style: "currency", currency: "RUB", maximumFractionDigits: 0 }).format(kopecks / 100);
  if (shop.isLoading) return <section className={styles.loading} aria-label={l("Загружаем пакеты Либр", "Loading Libra bundles")} />;
  if (shop.isError || !shop.data) return <section className={styles.catalogState} role="alert"><strong>{l("Не удалось загрузить пакеты Либр", "Could not load Libra bundles")}</strong><p>{l("Проверьте соединение и попробуйте ещё раз.", "Check your connection and try again.")}</p><button type="button" className="btn btn-secondary" onClick={() => shop.refetch()}>{l("Повторить", "Try again")}</button></section>;
  if (shop.data.packages.length === 0) return <section className={styles.catalogState}><strong>{l("Пакеты Либр пока не опубликованы", "Libra bundles are not published yet")}</strong><p>{l("Вернитесь немного позже.", "Please check back later.")}</p></section>;
  return <section className={styles.section} aria-labelledby="libra-top-up-title">
    <div className={styles.heading}><div><span>{l("Пополнить кошелёк", "Top up wallet")}</span><h2 id="libra-top-up-title">{l("Добавить Либры", "Add Libra")}</h2></div><p>{l("Купленные Либры хранятся отдельно от наград за чтение.", "Purchased Libra is kept separate from reading rewards.")}</p></div>
    <div className={styles.readingNotice}><strong>{l("Чтение остаётся бесплатным", "Reading remains free")}</strong><p>{l("Либры не открывают доступ к манге или главам. Они нужны только для дополнительного оформления профиля, например рамок аватара.", "Libra does not unlock manga or chapters. It is only used for optional profile customization, such as avatar frames.")}</p></div>
    {shop.data.test_mode && <div className={styles.test}><ShieldCheck aria-hidden /><strong>{l("Тестовый режим", "Test mode")}</strong><span>{l("Реальные деньги не списываются", "No real money is charged")}</span></div>}
    <div className={styles.packages}>{shop.data.packages.map((item, index) => <article key={item.slug}>
      <span className={styles.index}>{String(index + 1).padStart(2, "0")}</span><h3>{locale === "ru" ? item.name_ru : item.name_en}</h3>
      <strong>{new Intl.NumberFormat(locale === "ru" ? "ru-RU" : "en-US").format(item.libra_amount)} <small>{l("либр", "Libra")}</small></strong>
      <div className={styles.price}><span>{l("Стоимость", "Price")}</span><strong>{price(item.price_kopecks)}</strong></div>
      <button type="button" disabled={!shop.data.enabled || checkout.isLoading} aria-label={shop.data.enabled ? isAuthenticated ? l(`Купить пакет «${item.name_ru}» за ${price(item.price_kopecks)}`, `Buy “${item.name_en}” bundle for ${price(item.price_kopecks)}`) : l(`Войти и купить пакет «${item.name_ru}» за ${price(item.price_kopecks)}`, `Sign in to buy “${item.name_en}” for ${price(item.price_kopecks)}`) : undefined} onClick={() => isAuthenticated ? checkout.mutate(item.slug) : window.location.assign("/login?next=%2Fprofile%2Flibra")}>{shop.data.enabled ? l("Купить", "Buy") : l("Подключаем оплату", "Payments coming soon")}{shop.data.enabled && <ArrowUpRight aria-hidden />}</button>
    </article>)}</div>
    <p className={styles.terms}>{l("Нажимая кнопку оплаты, вы принимаете условия", "By proceeding to payment, you accept the")} <Link href="/payment-terms">{l("публичной оферты", "public offer")}</Link>.</p>
    {checkout.isError && <p className={styles.error} role="alert">{l("Не удалось открыть оплату. Попробуйте ещё раз.", "Could not open checkout. Please try again.")}</p>}
  </section>;
}
