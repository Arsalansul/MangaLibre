"use client";

import Link from "next/link";
import { useEffect, useState } from "react";
import { useRouter } from "next/navigation";
import { AlertTriangle, ArrowRight, Check, ChevronLeft, ChevronRight, ExternalLink, Merge, Plus, Search, SkipForward } from "lucide-react";
import { fetchAmbiguousMwx, fetchMe, fetchTitle, fetchTitleSources, mergeTitles, mergeTitlesAndLink, resolveAmbiguousGroup } from "@/lib/api";
import { useAuth } from "@/lib/auth";
import type {
  AmbiguousDuplicatePair, AmbiguousGroup, AmbiguousMwxCandidate, AmbiguousTitleMatch, Title, TitleSource,
} from "@/types/types";
import styles from "./ambiguous.module.css";

const STATUS_LABELS: Record<string, string> = {
  ongoing: "выходит", completed: "завершён", hiatus: "приостановлен", cancelled: "отменён",
};

// What the matcher compared, in the words an administrator would use. The
// verdicts are shown even when they disagree with the ranking: the score is an
// argument, and the reader has to be able to check it.
const SIGNAL_LABELS: Record<string, string> = {
  name: "название", authors: "автор", description: "описание", genres: "жанры", status: "статус",
  edition: "издание",
};
const SIGNAL_VERDICTS: Record<string, string> = {
  exact: "точно", partial: "частично", weak: "слабо", none: "нет",
  match: "совпадает", differ: "расходится", unknown: "нет данных",
};
const AGREEING = new Set(["exact", "partial", "match"]);

// Sources are identified by the address of their own page, so the card can
// link straight back to what it was read from -- the fastest way to settle a
// case the stored metadata cannot.
const readable = (url: string) => url.replace(/^https?:\/\//, "").replace(/\/$/, "");

type ManualMergeTitle = { title: Title; sources: TitleSource[] };

// The decision is "same work or not", and it is made by comparing the few
// facts that differ between two works with the same name. Anything absent is
// shown as absent: a missing author on one side is itself an argument.
function Facts({ authors, year, status, chapters }: {
  authors: string[]; year?: number | null; status: string | null; chapters?: number;
}) {
  const entries: [string, string][] = [
    ["Автор", authors.length ? authors.join(", ") : "—"],
    ...(year !== undefined ? [["Год", year ? String(year) : "—"] as [string, string]] : []),
    ["Статус", status ? STATUS_LABELS[status] || status : "—"],
    // How full the local card already is. Of two works sharing a name the one
    // that is already being read is almost always the one a source means.
    ...(chapters !== undefined ? [["Глав", String(chapters)] as [string, string]] : []),
  ];
  return <dl className={styles.facts}>
    {entries.map(([label, value]) => <div key={label}><dt>{label}</dt><dd>{value}</dd></div>)}
  </dl>;
}

function Signals({ signals }: { signals: Record<string, string> }) {
  const entries = Object.keys(SIGNAL_LABELS).filter((key) => signals[key]);
  if (!entries.length) return null;
  return <ul className={styles.signals}>
    {entries.map((key) => {
      const verdict = signals[key];
      const tone = AGREEING.has(verdict) ? styles.agrees : verdict === "differ" ? styles.differs : styles.unsure;
      return <li key={key} className={tone}>{SIGNAL_LABELS[key]}: {SIGNAL_VERDICTS[verdict] || verdict}</li>;
    })}
  </ul>;
}

export default function AmbiguousAdminPage() {
  const router = useRouter();
  const { user, isAuthenticated, loadFromStorage, setUser } = useAuth();
  const [authReady, setAuthReady] = useState(false);
  const [groups, setGroups] = useState<AmbiguousGroup[]>([]);
  const [total, setTotal] = useState(0);
  const [cards, setCards] = useState(0);
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(true);
  const [ids, setIds] = useState<Record<string, string>>({});
  const [excluded, setExcluded] = useState<Record<number, boolean>>({});
  const [busy, setBusy] = useState<string | null>(null);
  const [message, setMessage] = useState("");
  const [manualKeepId, setManualKeepId] = useState("");
  const [manualDropId, setManualDropId] = useState("");
  const [manualPreview, setManualPreview] = useState<{
    keep: ManualMergeTitle; drop: ManualMergeTitle;
  } | null>(null);

  useEffect(() => { loadFromStorage(); setAuthReady(true); }, [loadFromStorage]);
  useEffect(() => { if (authReady && !isAuthenticated) router.replace("/login?next=%2Fadmin%2Fambiguous"); }, [authReady, isAuthenticated, router]);
  useEffect(() => { if (user && !user.is_admin) router.replace("/"); }, [router, user]);
  useEffect(() => {
    if (!isAuthenticated || user) return;
    void fetchMe().then(setUser).catch(() => setMessage("Не удалось подтвердить доступ администратора."));
  }, [isAuthenticated, setUser, user]);

  const load = async () => {
    setMessage("");
    setLoading(true);
    try {
      const data = await fetchAmbiguousMwx(page);
      setGroups(data.items); setTotal(data.total); setCards(data.cards);
      setExcluded({});
    } catch { setMessage("Не удалось загрузить очередь. Обновите страницу или проверьте backend."); }
    finally { setLoading(false); }
  };
  useEffect(() => { if (user?.is_admin) void load(); }, [user, page]);

  const chosen = (group: AmbiguousGroup) => group.sources.filter((source) => !excluded[source.id]);

  const resolve = async (group: AmbiguousGroup, action: "link" | "create" | "skip", titleId?: number) => {
    const sources = chosen(group);
    if (!sources.length) { setMessage("В этой группе не выбрано ни одной карточки источника."); return; }
    setBusy(group.key); setMessage("");
    try {
      const result = await resolveAmbiguousGroup(sources.map((source) => source.id), action, titleId);
      const done = new Set(result.resolved);
      setGroups((current) => current
        .map((item) => item.key === group.key
          ? { ...item, sources: item.sources.filter((source) => !done.has(source.id)) } : item)
        .filter((item) => item.sources.length));
      setCards((value) => Math.max(0, value - done.size));
      if (done.size === group.sources.length) setTotal((value) => Math.max(0, value - 1));
      const applied = action === "skip"
        ? `Пропущено карточек: ${done.size}.`
        : `Привязано карточек: ${done.size}${result.title_id ? `, тайтл #${result.title_id}` : ""}.`;
      const refused = result.failed.length
        ? ` Не удалось: ${result.failed.map((item) => `${item.source_key} — ${item.detail}`).join("; ")}`
        : "";
      setMessage(applied + refused);
    } catch { setMessage("Не удалось применить решение. Проверьте выбранный ID и повторите."); }
    finally { setBusy(null); }
  };

  // Half the queue is not a dispute at all: the catalogue holds the same work
  // twice, so every answer to "which of these two" is wrong and the pair itself
  // is what has to go. Irreversible, and it moves other people's chapters and
  // ratings, so it is confirmed by name rather than by id alone.
  const merge = async (group: AmbiguousGroup, pair: AmbiguousDuplicatePair) => {
    const keep = group.matches.find((match) => match.id === pair.keep);
    const drop = group.matches.find((match) => match.id === pair.drop);
    if (!keep || !drop) return;
    if (!window.confirm(
      `Объединить «${drop.title}» #${drop.id} в «${keep.title}» #${keep.id}?\n`
      + `Главы, оценки, закладки и привязки источников перейдут к #${keep.id}, `
      + `а #${drop.id} перестанет существовать. Отменить будет нельзя.`)) return;
    setBusy(group.key);
    try {
      const result = await mergeTitles(pair.keep, pair.drop);
      await load();
      setMessage(`Тайтл #${result.dropped} объединён в #${result.kept}: `
        + `сведено глав — ${result.chapters_folded}, снято с очереди карточек — ${result.queue_settled}.`);
    } catch { setMessage("Не удалось объединить тайтлы. Обновите страницу и попробуйте снова."); }
    finally { setBusy(null); }
  };

  const mergeHere = async (group: AmbiguousGroup, keepId: number) => {
    if (group.matches.length !== 2) return;
    const keep = group.matches.find((match) => match.id === keepId);
    const drop = group.matches.find((match) => match.id !== keepId);
    const sources = chosen(group);
    if (!keep || !drop || !sources.length) return;
    if (!window.confirm(
      `Оставить «${keep.title}» #${keep.id}, объединить в него «${drop.title}» #${drop.id} `
      + `и сразу привязать ${sources.length === 1 ? "карточку источника" : `карточки источников (${sources.length})`}?\n`
      + `Все данные #${drop.id} перейдут к #${keep.id}. Отменить это действие будет нельзя.`)) return;
    setBusy(group.key); setMessage("");
    try {
      const result = await mergeTitlesAndLink(
        keep.id, drop.id, sources.map((source) => source.id));
      await load();
      setMessage(`Тайтл #${result.dropped} объединён в #${result.kept}; `
        + `привязано карточек источников: ${result.resolved.length}.`);
    } catch { setMessage("Не удалось объединить и привязать. Данные не изменены; обновите страницу и попробуйте снова."); }
    finally { setBusy(null); }
  };

  const inspectManualMerge = async () => {
    const keepId = Number(manualKeepId);
    const dropId = Number(manualDropId);
    setManualPreview(null); setMessage("");
    if (!Number.isInteger(keepId) || keepId < 1 || !Number.isInteger(dropId) || dropId < 1) {
      setMessage("Укажите два существующих числовых ID."); return;
    }
    if (keepId === dropId) { setMessage("Нужны два разных тайтла."); return; }
    setBusy("manual-inspect");
    try {
      const [keepTitle, keepSources, dropTitle, dropSources] = await Promise.all([
        fetchTitle(keepId), fetchTitleSources(keepId), fetchTitle(dropId), fetchTitleSources(dropId),
      ]);
      setManualPreview({
        keep: { title: keepTitle, sources: keepSources },
        drop: { title: dropTitle, sources: dropSources },
      });
    } catch { setMessage("Не удалось найти один из тайтлов. Проверьте ID."); }
    finally { setBusy(null); }
  };

  const mergeManual = async () => {
    if (!manualPreview) return;
    const keep = manualPreview.keep.title;
    const drop = manualPreview.drop.title;
    if (!window.confirm(
      `Объединить «${drop.title}» #${drop.id} в «${keep.title}» #${keep.id}?\n`
      + `Все данные перейдут к #${keep.id}, а #${drop.id} перестанет существовать. Отменить будет нельзя.`)) return;
    setBusy("manual-merge"); setMessage("");
    try {
      const result = await mergeTitles(keep.id, drop.id);
      setManualDropId(""); setManualPreview(null);
      await load();
      setMessage(`Тайтл #${result.dropped} объединён в #${result.kept}: `
        + `сведено глав — ${result.chapters_folded}, снято с очереди карточек — ${result.queue_settled}.`);
    } catch { setMessage("Не удалось объединить тайтлы. Возможно, один из них уже был удалён."); }
    finally { setBusy(null); }
  };

  const renderManualTitle = (entry: ManualMergeTitle, role: "keep" | "drop") => {
    const title = entry.title;
    return <article className={`${styles.manualCard} ${role === "keep" ? styles.manualKeep : styles.manualDrop}`}>
      {title.cover_image ? <img src={title.cover_image} alt="" /> : <div className={styles.manualCover} />}
      <div>
        <span>{role === "keep" ? "Останется" : "Будет объединён"}</span>
        <h3>{title.title}</h3>
        <Link href={`/title/${title.id}`} target="_blank">#{title.id}<ExternalLink aria-hidden="true" /></Link>
        <p>{[title.year, title.status && (STATUS_LABELS[title.status] || title.status)].filter(Boolean).join(" · ") || "Метаданных мало"}</p>
        <small>{entry.sources.length
          ? `Источники: ${entry.sources.map((source) => source.source_name).join(", ")}`
          : "Привязанных источников нет"}</small>
      </div>
    </article>;
  };

  if (!isAuthenticated || !user) return <main className={styles.page}><p>Проверяем доступ…</p></main>;
  if (!user.is_admin) return null;
  const pages = Math.max(1, Math.ceil(total / 25));

  const renderSource = (group: AmbiguousGroup, source: AmbiguousMwxCandidate) => <div className={styles.candidate} key={source.id}>
    {source.cover_image ? <img src={source.cover_image} alt="" /> : <div className={styles.cover} />}
    <div className={styles.candidateBody}>
      <span>{source.source_key}</span>
      <h3>{source.catalog_title}</h3>
      <Facts authors={source.authors} status={source.status} />
      {source.alt_titles.length > 1 && <p className={styles.alt}>{source.alt_titles.slice(1).join(" · ")}</p>}
      {source.description && <p className={styles.summary}>{source.description}</p>}
      {source.source_title_id.startsWith("http")
        ? <a className={styles.origin} href={source.source_title_id} target="_blank" rel="noreferrer">
            {readable(source.source_title_id)}<ExternalLink aria-hidden="true" />
          </a>
        : <small>{source.source_title_id}</small>}
    </div>
    {group.sources.length > 1 && <label className={styles.pick}>
      <input type="checkbox" checked={!excluded[source.id]}
             onChange={(event) => setExcluded({ ...excluded, [source.id]: !event.target.checked })} />
      <span>решать вместе</span>
    </label>}
  </div>;

  const renderMatch = (group: AmbiguousGroup, match: AmbiguousTitleMatch) => {
    const mapped = Object.keys(match.mapped_sources).sort();
    // The same source cannot deliver two different pages for one local work,
    // so a card whose source already points elsewhere is a link that will be
    // refused. Say it here rather than after the click.
    const taken = chosen(group).filter((source) =>
      match.mapped_sources[source.source_key]
      && match.mapped_sources[source.source_key] !== source.source_title_id);
    return <div className={styles.match} key={match.id}>
    {match.cover_image ? <img src={match.cover_image} alt="" /> : <div className={styles.cover} />}
    <div className={styles.matchBody}>
      <div className={styles.matchHead}>
        <strong>{match.title}</strong>
        <Link href={`/title/${match.id}`} target="_blank">#{match.id}<ExternalLink aria-hidden="true" /></Link>
      </div>
      <Facts authors={match.authors} year={match.year} status={match.status} chapters={match.chapters} />
      {match.signals && <Signals signals={match.signals} />}
      {mapped.length > 0 && <p className={styles.mapped}>уже привязан: {mapped.join(" · ")}</p>}
      {taken.length > 0 && <p className={styles.taken}>
        <AlertTriangle aria-hidden="true" />
        {taken.map((source) => source.source_key).join(", ")} ведёт у него на другую страницу
      </p>}
      {match.description && <p className={styles.summary}>{match.description}</p>}
    </div>
    <div className={styles.verdict}>
      {match.score !== null && <span className={styles.score} title="Балл совпадения">{match.score.toFixed(2)}</span>}
      <button disabled={busy === group.key} onClick={() => void resolve(group, "link", match.id)}>Привязать</button>
      {group.matches.length === 2 && <button className={styles.mergeHere} disabled={busy === group.key}
        onClick={() => void mergeHere(group, match.id)}>Объединить сюда</button>}
    </div>
  </div>;
  };

  const renderDuplicate = (group: AmbiguousGroup, pair: AmbiguousDuplicatePair) => {
    const keep = group.matches.find((match) => match.id === pair.keep);
    const drop = group.matches.find((match) => match.id === pair.drop);
    if (!keep || !drop) return null;
    return <div className={styles.duplicate} key={`${pair.keep}-${pair.drop}`}>
      <Merge aria-hidden="true" />
      <div className={styles.duplicateBody}>
        <strong>Похоже, это один тайтл, заведённый дважды</strong>
        {/* Which row survives is not a matter of taste: the one carrying
            chapters readers are part way through is the one the site has
            been serving, and the other is the copy. */}
        <p>
          Остаётся «{keep.title}» #{keep.id} ({keep.chapters} глав),
          в него уходит «{drop.title}» #{drop.id} ({drop.chapters} глав).
        </p>
        <Signals signals={pair.signals} />
      </div>
      <button disabled={busy === group.key} onClick={() => void merge(group, pair)}>
        Объединить
      </button>
    </div>;
  };

  return <main className={styles.page}>
    <header className={styles.heading}>
      <div><h1>Спорные тайтлы</h1><p>Одно произведение — одна карточка, даже если его принесли четыре источника. Выберите существующий тайтл, создайте отдельный или отложите случай.</p></div>
      <div className={styles.count}><AlertTriangle aria-hidden="true" /><strong>{total}</strong><span>произведений ожидают решения</span></div>
    </header>
    <section className={styles.manualMerge} aria-labelledby="manual-merge-title">
      <div className={styles.manualIntro}>
        <Merge aria-hidden="true" />
        <div><h2 id="manual-merge-title">Объединить по ID</h2><p>Для дублей, которых нет в автоматической очереди. Сначала проверьте обе карточки.</p></div>
      </div>
      <form onSubmit={(event) => { event.preventDefault(); void inspectManualMerge(); }}>
        <label><span>Оставить</span><input inputMode="numeric" value={manualKeepId} onChange={(event) => { setManualKeepId(event.target.value); setManualPreview(null); }} placeholder="ID основной карточки" /></label>
        <ArrowRight aria-hidden="true" />
        <label><span>Объединить</span><input inputMode="numeric" value={manualDropId} onChange={(event) => { setManualDropId(event.target.value); setManualPreview(null); }} placeholder="ID дубликата" /></label>
        <button disabled={busy !== null}><Search aria-hidden="true" />Проверить</button>
      </form>
      {manualPreview && <div className={styles.manualPreview}>
        {renderManualTitle(manualPreview.keep, "keep")}
        <ArrowRight aria-hidden="true" />
        {renderManualTitle(manualPreview.drop, "drop")}
        <button className={styles.manualCommit} disabled={busy !== null} onClick={() => void mergeManual()}>
          <Merge aria-hidden="true" />Объединить тайтлы
        </button>
      </div>}
    </section>
    <div className={styles.toolbar}>
      <span>{cards} карточек источников со всех MWX</span>
      <span>Страница {page} из {pages}</span>
    </div>
    {message && <p className={styles.message} role="status">{message}</p>}
    {loading && <p className={styles.message} role="status">Загружаем очередь…</p>}
    {!loading && !groups.length && !message && <div className={styles.empty}><Check aria-hidden="true" /><h2>Очередь разобрана</h2><p>Спорных привязок сейчас нет.</p></div>}
    <section className={styles.list}>
      {groups.map((group) => <article className={styles.row} key={group.key}>
        <div className={styles.work}>
          <h2>{group.title}</h2>
          <span>{group.sources.length} источник{group.sources.length === 1 ? "" : group.sources.length < 5 ? "а" : "ов"}</span>
        </div>
        <div className={styles.sources}>{group.sources.map((source) => renderSource(group, source))}</div>
        <div className={styles.matches}>
          {group.duplicates.map((pair) => renderDuplicate(group, pair))}
          {group.matches.map((match) => renderMatch(group, match))}
          <form onSubmit={(event) => { event.preventDefault(); const id = Number(ids[group.key]); if (Number.isInteger(id) && id > 0) void resolve(group, "link", id); }}>
            <input inputMode="numeric" aria-label="Локальный ID тайтла" value={ids[group.key] || ""} onChange={(event) => setIds({ ...ids, [group.key]: event.target.value })} placeholder="Другой локальный ID" />
            <button disabled={busy === group.key}>Привязать по ID</button>
          </form>
        </div>
        <div className={styles.actions}>
          <button disabled={busy === group.key} onClick={() => void resolve(group, "create")}><Plus aria-hidden="true" />Создать отдельный</button>
          <button disabled={busy === group.key} onClick={() => void resolve(group, "skip")}><SkipForward aria-hidden="true" />Пропустить</button>
        </div>
      </article>)}
    </section>
    <nav className={styles.pagination} aria-label="Страницы очереди">
      <button disabled={page <= 1} onClick={() => setPage(page - 1)}><ChevronLeft aria-hidden="true" />Назад</button>
      <button disabled={page >= pages} onClick={() => setPage(page + 1)}>Дальше<ChevronRight aria-hidden="true" /></button>
    </nav>
  </main>;
}
