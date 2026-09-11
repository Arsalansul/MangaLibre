"use client";

import { ChevronDown, ExternalLink, LoaderCircle, Search } from "lucide-react";
import { useEffect, useMemo, useState } from "react";
import { useRouter } from "next/navigation";
import { fetchExternalSearchSources, importExternalTitle, searchExternalTitles } from "@/lib/api";
import type { ExternalSearchSource, PublicExternalTitleCandidate } from "@/types/types";
import { localize, useUiLocale } from "@/stores/ui-locale";

export function ExternalTitleSearch({ query, defaultOpen = false, hasLocalResults = false }: { query: string; defaultOpen?: boolean; hasLocalResults?: boolean }) {
  const locale = useUiLocale((state) => state.locale);
  const router = useRouter();
  const [sources, setSources] = useState<ExternalSearchSource[]>([]);
  const [selected, setSelected] = useState("");
  const [items, setItems] = useState<PublicExternalTitleCandidate[]>([]);
  const [searched, setSearched] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const [importing, setImporting] = useState("");
  const [open, setOpen] = useState(defaultOpen);
  const source = useMemo(() => sources.find((item) => item.key === selected), [selected, sources]);

  useEffect(() => {
    let active = true;
    fetchExternalSearchSources().then((available) => {
      if (!active) return;
      setSources(available);
      setSelected((current) => current || available[0]?.key || "");
    }).catch(() => active && setError(localize(locale, "Не удалось загрузить список источников", "Could not load sources")));
    return () => { active = false; };
  }, [locale]);

  useEffect(() => { setItems([]); setSearched(false); setError(""); setOpen(defaultOpen); }, [defaultOpen, query]);

  async function submit() {
    if (!selected || loading) return;
    setLoading(true); setSearched(false); setError(""); setItems([]);
    try { setItems(await searchExternalTitles(selected, query)); setSearched(true); }
    catch { setError(localize(locale, `${source?.name || "Источник"} сейчас не отвечает. Попробуйте позже.`, `${source?.name || "Source"} is unavailable. Try again later.`)); }
    finally { setLoading(false); }
  }

  async function addTitle(item: PublicExternalTitleCandidate) {
    if (!selected || importing) return;
    setImporting(item.source_id); setError("");
    try {
      const result = await importExternalTitle(selected, item);
      router.push(`/title/${result.title_id}`);
    } catch {
      setError(localize(locale, "Не удалось добавить тайтл. Возможно, найдено неоднозначное совпадение.", "Could not add the title. The match may be ambiguous."));
      setImporting("");
    }
  }

  return <section className={`${hasLocalResults ? "mb-7" : "mx-auto mt-8 max-w-3xl border-t border-border pt-7"}`} aria-labelledby="external-search-title">
    <button type="button" className={`btn btn-secondary inline-flex min-h-11 w-full items-center justify-center gap-2 sm:w-auto ${open && !hasLocalResults ? "hidden" : ""}`} aria-expanded={open} aria-controls="external-search-panel" onClick={() => setOpen((value) => !value)}>
      {hasLocalResults ? localize(locale, "Не тот тайтл? Искать в источниках", "Not the right title? Search sources") : localize(locale, "Искать в источниках", "Search sources")}
      <ChevronDown className={`h-4 w-4 transition-transform ${open ? "rotate-180" : ""}`} aria-hidden="true" />
    </button>
    {open ? <div id="external-search-panel" className={hasLocalResults ? "mt-4 border-y border-border py-6" : ""}>
    <h2 id="external-search-title" className="text-xl text-foreground">{localize(locale, "Поиск во внешнем источнике", "Search an external source")}</h2>
    <p className="mt-2 max-w-[68ch] text-sm text-muted-foreground">{localize(locale, "Выберите ресурс — запрос отправится только после нажатия кнопки.", "Choose a source. The request starts only when you press the button.")}</p>
    <div className="mt-5 grid gap-3 sm:grid-cols-[minmax(0,1fr)_auto]">
      <label className="sr-only" htmlFor="external-search-source">{localize(locale, "Источник", "Source")}</label>
      <select id="external-search-source" className="input min-h-11 w-full text-base" value={selected} onChange={(event) => { setSelected(event.target.value); setItems([]); setSearched(false); setError(""); }} disabled={!sources.length || loading}>
        {sources.map((item) => <option key={item.key} value={item.key}>{item.name} · {item.language === "multi" ? localize(locale, "разные языки", "multiple languages") : item.language.toUpperCase()}</option>)}
      </select>
      <button type="button" className="btn btn-primary inline-flex min-h-11 items-center justify-center gap-2" onClick={submit} disabled={!selected || loading}>
        {loading ? <LoaderCircle className="h-4 w-4 animate-spin" aria-hidden="true" /> : <Search className="h-4 w-4" aria-hidden="true" />}
        {loading ? localize(locale, "Ищем…", "Searching…") : localize(locale, `Искать на ${source?.name || "…"}`, `Search ${source?.name || "…"}`)}
      </button>
    </div>
    <div className="mt-5" aria-live="polite">
      {error ? <p className="text-sm text-[var(--danger)]" role="alert">{error}</p> : null}
      {searched && items.length === 0 ? <p className="text-sm text-muted-foreground">{localize(locale, `На ${source?.name || "источнике"} ничего не найдено.`, `Nothing found on ${source?.name || "the source"}.`)}</p> : null}
      {items.length ? <div className="divide-y divide-border border-y border-border">{items.map((item) => <div key={item.source_id} className="group flex min-w-0 items-center gap-4 py-3 text-start">
        <div className="h-16 w-12 shrink-0 overflow-hidden bg-muted">{item.cover_url ? <img src={item.cover_url} alt="" className="h-full w-full object-cover" loading="lazy" /> : null}</div>
        <span className="min-w-0 flex-1 line-clamp-2 text-foreground group-hover:text-[var(--link)]">{item.title}</span>
        {selected === "mangadex" || item.source_id.startsWith("http") ? <a href={selected === "mangadex" ? `https://mangadex.org/title/${item.source_id}` : item.source_id} target="_blank" rel="noreferrer" className="hidden p-2 text-muted-foreground hover:text-[var(--link)] sm:block" aria-label={localize(locale, "Открыть на источнике", "Open on source")}><ExternalLink className="h-4 w-4" aria-hidden="true" /></a> : null}
        {source?.importable ? <button type="button" className="btn btn-secondary shrink-0 text-sm" onClick={() => addTitle(item)} disabled={Boolean(importing)}>{importing === item.source_id ? localize(locale, "Добавляем…", "Adding…") : localize(locale, "Добавить", "Add")}</button> : <a href={item.source_id} target="_blank" rel="noreferrer" className="btn btn-secondary shrink-0 text-sm">{localize(locale, "Открыть", "Open")}</a>}
      </div>)}</div> : null}
    </div>
    </div> : null}
  </section>;
}
