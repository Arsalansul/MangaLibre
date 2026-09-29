"use client";

import { Keyboard, Search, Smile } from "lucide-react";
import { type RefObject, useMemo, useRef, useState } from "react";
import styles from "./emoji-textarea.module.css";

type Locale = "ru" | "en";

const CATEGORIES = [
  { id:"faces", icon:"😀", ru:"Эмоции", en:"Smileys", keys:"эмоции лицо смех грусть злость любовь reaction face smile laugh sad angry love", items:"😀 😃 😄 😁 😆 😅 😂 🤣 🥲 🥹 😊 😇 🙂 🙃 😉 😌 😍 🥰 😘 😗 😙 😚 😋 😛 😝 😜 🤪 🤨 🧐 🤓 😎 🥸 🤩 🥳 😏 😒 😞 😔 😟 😕 🙁 ☹️ 😣 😖 😫 😩 🥺 😢 😭 😤 😠 😡 🤬 🤯 😳 🥵 🥶 😱 😨 😰 😥 😓 🤗 🤔 🫣 🤭 🫢 🫡 🤫 🫠 🤥 😶 😐 😑 😬 🙄 😯 😦 😧 😮 😲 🥱 😴 🤤 😪 😵 🤐 🥴 🤢 🤮 🤧 😷 🤒 🤕" },
  { id:"gestures", icon:"👋", ru:"Жесты", en:"Gestures", keys:"жесты руки пальцы согласие привет applause hand finger yes hello", items:"👋 🤚 🖐️ ✋ 🖖 🫱 🫲 🫳 🫴 👌 🤌 🤏 ✌️ 🤞 🫰 🤟 🤘 🤙 👈 👉 👆 🖕 👇 ☝️ 🫵 👍 👎 ✊ 👊 🤛 🤜 👏 🙌 🫶 👐 🤲 🤝 🙏 ✍️ 💅 🤳 💪 🦾 🦿 🦵 🦶 👂 👃 👀 👁️ 🧠 🫀 🫁 🗣️ 👤 👥 🫂" },
  { id:"hearts", icon:"❤️", ru:"Любовь", en:"Love", keys:"любовь сердце дружба искры праздник love heart friendship sparkle", items:"❤️ 🩷 🧡 💛 💚 💙 🩵 💜 🤎 🖤 🩶 🤍 💔 ❤️‍🔥 ❤️‍🩹 ❣️ 💕 💞 💓 💗 💖 💘 💝 💟 💌 💋 🫶 💐 🌹 🥀 🌸 🌺 🌷 ✨ ⭐ 🌟 💫 ⚡ 🔥 🌈 ☀️ 🌙 🎉 🎊 🎈 🎁 🥰 😍 😘" },
  { id:"animals", icon:"🐱", ru:"Животные", en:"Animals", keys:"животные кот собака птица природа animal cat dog bird nature", items:"🐶 🐱 🐭 🐹 🐰 🦊 🐻 🐼 🐻‍❄️ 🐨 🐯 🦁 🐮 🐷 🐸 🐵 🙈 🙉 🙊 🐒 🐔 🐧 🐦 🐤 🦆 🦅 🦉 🦇 🐺 🐗 🐴 🦄 🐝 🪲 🦋 🐌 🐞 🐜 🕷️ 🦂 🐢 🐍 🦎 🐙 🦑 🦀 🐠 🐟 🐡 🦈 🐬 🐳 🐊 🐆 🦓 🦍 🐘 🦛 🦏 🐪 🦒 🦘 🦬 🐄 🐎 🐖 🐏 🦙 🐐 🦌 🐕 🐈 🪶 🌿 🍀 🌵 🌴 🌲 🌳 🍁 🍄" },
  { id:"food", icon:"🍕", ru:"Еда", en:"Food", keys:"еда напитки фрукты кофе food drink fruit coffee", items:"🍏 🍎 🍐 🍊 🍋 🍌 🍉 🍇 🍓 🫐 🍈 🍒 🍑 🥭 🍍 🥥 🥝 🍅 🥑 🥦 🥬 🥒 🌶️ 🫑 🌽 🥕 🫒 🧄 🧅 🥔 🍠 🥐 🥯 🍞 🥖 🥨 🧀 🥚 🍳 🧈 🥞 🧇 🥓 🥩 🍗 🍖 🌭 🍔 🍟 🍕 🫓 🥪 🌮 🌯 🥙 🧆 🍜 🍝 🍣 🍱 🥟 🍤 🍚 🍛 🍲 🥗 🍿 🧂 🍩 🍪 🎂 🍰 🧁 🍫 🍬 🍭 🍯 ☕ 🍵 🧋 🥤 🍺 🍻 🥂 🍷 🍸 🍹 🧃 🧊" },
  { id:"activities", icon:"🎮", ru:"Занятия", en:"Activities", keys:"игры спорт музыка искусство game sport music art", items:"⚽ 🏀 🏈 ⚾ 🥎 🎾 🏐 🏉 🥏 🎱 🪀 🏓 🏸 🥅 🏒 🏑 🥍 🏏 ⛳ 🏹 🎣 🤿 🥊 🥋 🎽 🛹 🛼 🛷 ⛸️ 🥌 🎿 🏂 🪂 🏋️ 🤼 🤸 ⛹️ 🤺 🤾 🏌️ 🏇 🧘 🏄 🏊 🚴 🧗 🎮 🕹️ 🎲 ♟️ 🎯 🎳 🎰 🧩 🎨 🧵 🧶 🎭 🎤 🎧 🎼 🎹 🥁 🎷 🎺 🎸 🎻 🎬 📚 ✏️ 🖊️" },
  { id:"travel", icon:"🚀", ru:"Места", en:"Travel", keys:"путешествия транспорт места погода travel transport places weather", items:"🚗 🚕 🚙 🚌 🚎 🏎️ 🚓 🚑 🚒 🚐 🛻 🚚 🚜 🛵 🏍️ 🚲 🛴 🚨 🚥 🚧 ⚓ ⛵ 🚤 🛳️ ✈️ 🛫 🛬 🚁 🚀 🛸 🚉 🚇 🚆 🗺️ 🗿 🗽 🗼 🏰 🏯 🏟️ 🎡 🎢 ⛲ 🏖️ 🏝️ 🏜️ 🌋 ⛰️ 🏕️ ⛺ 🏠 🏢 🏥 🏦 🏨 🌍 🌎 🌏 🌐 🧭 ⌛ ⏰ 🌤️ ⛈️ 🌨️ ❄️ ☂️ 🌊" },
  { id:"symbols", icon:"💡", ru:"Символы", en:"Symbols", keys:"символы знаки предметы работа техника symbols signs objects tech", items:"✅ ❌ ❓ ❗ ‼️ ⁉️ ⭕ 🚫 ⚠️ ♻️ 💯 🔞 🔔 🔕 📢 💬 💭 🗯️ 💡 🔍 🔎 🔒 🔓 🔑 🛠️ ⚙️ 🧲 🧪 🧬 💊 🩹 📌 📍 📎 🖇️ 📏 ✂️ 📝 📅 📈 📉 📊 📱 💻 ⌨️ 🖥️ 🖨️ 🖱️ 💾 💿 📷 📸 📹 🎥 📺 📻 🎙️ 🔋 🔌 💸 💰 💳 🧾 ✉️ 📩 📦 🏆 🥇 🥈 🥉 ✔️ ➕ ➖ ➗ ♾️ ©️ ®️ ™️" },
] as const;

export interface EmojiTextareaProps {
  value: string;
  onChange: (value: string) => void;
  locale: Locale;
  textareaRef?: RefObject<HTMLTextAreaElement>;
  className?: string;
  rows?: number;
  maxLength?: number;
  minLength?: number;
  required?: boolean;
  autoFocus?: boolean;
  placeholder?: string;
  ariaLabel?: string;
  onFocus?: () => unknown;
}

export function EmojiTextarea({ value, onChange, locale, textareaRef, className, rows, maxLength, minLength, required, autoFocus, placeholder, ariaLabel, onFocus }: EmojiTextareaProps) {
  const ownRef = useRef<HTMLTextAreaElement>(null);
  const ref = textareaRef ?? ownRef;
  const selectionRef = useRef({ start: value.length, end: value.length });
  const [open, setOpen] = useState(false);
  const [category, setCategory] = useState("faces");
  const [query, setQuery] = useState("");
  const l = (ru: string, en: string) => locale === "ru" ? ru : en;
  const visible = useMemo(() => {
    const needle = query.trim().toLocaleLowerCase(locale);
    const groups = needle ? CATEGORIES.filter((group) => `${group.ru} ${group.en} ${group.keys}`.toLocaleLowerCase(locale).includes(needle)) : CATEGORIES.filter((group) => group.id === category);
    return groups.flatMap((group) => group.items.split(" "));
  }, [category, locale, query]);
  const isTouchInput = () => typeof window !== "undefined" && window.matchMedia("(hover: none) and (pointer: coarse)").matches;
  const rememberSelection = () => {
    const field = ref.current;
    if (field) selectionRef.current = { start: field.selectionStart, end: field.selectionEnd };
  };
  const focusAtSelection = () => {
    const field = ref.current;
    if (!field) return;
    const position = Math.min(selectionRef.current.start, field.value.length);
    field.focus();
    field.setSelectionRange(position, position);
  };
  const restoreFocus = () => requestAnimationFrame(focusAtSelection);
  const insert = (emoji: string) => {
    const start = Math.min(selectionRef.current.start, value.length);
    const end = Math.min(selectionRef.current.end, value.length);
    const next = `${value.slice(0, start)}${emoji}${value.slice(end)}`;
    if (maxLength && next.length > maxLength) return;
    selectionRef.current = { start: start + emoji.length, end: start + emoji.length };
    onChange(next);
    if (!isTouchInput()) restoreFocus();
  };
  const togglePicker = () => {
    if (open) {
      setOpen(false);
      // Keep this inside the tap event: iOS only opens the virtual keyboard
      // reliably when focus is restored synchronously from a user gesture.
      focusAtSelection();
      return;
    }
    if (onFocus?.() === false) return;
    rememberSelection();
    if (isTouchInput()) ref.current?.blur();
    setOpen(true);
  };
  return <div className={styles.shell}>
    <textarea ref={ref} className={className} value={value} onChange={(event) => { selectionRef.current = { start: event.target.selectionStart, end: event.target.selectionEnd }; onChange(event.target.value); }} onSelect={rememberSelection} rows={rows} maxLength={maxLength} minLength={minLength} required={required} autoFocus={autoFocus} placeholder={placeholder} aria-label={ariaLabel} onFocus={onFocus} />
    <div className={styles.toolbar}>
      <button type="button" className={styles.trigger} aria-expanded={open} aria-label={open ? l("Закрыть панель эмодзи", "Close emoji picker") : l("Открыть эмодзи", "Open emoji")} onClick={togglePicker}>
        <Smile className={styles.desktopControl} aria-hidden />
        {open ? <Keyboard className={styles.touchControl} aria-hidden /> : <Smile className={styles.touchControl} aria-hidden />}
        <span className={styles.desktopControl}>{l("Эмодзи", "Emoji")}</span>
        <span className={styles.touchControl}>{open ? l("Клавиатура", "Keyboard") : l("Эмодзи", "Emoji")}</span>
      </button>
    </div>
    {open && <div className={styles.panel}>
      <label className={styles.search}><Search aria-hidden /><span className={styles.srOnly}>{l("Поиск эмодзи", "Search emoji")}</span><input value={query} onChange={(event) => setQuery(event.target.value)} placeholder={l("Поиск: сердце, еда, спорт...", "Search: heart, food, sport...")} /></label>
      <div className={styles.categories} role="group" aria-label={l("Категории эмодзи", "Emoji categories")}>{CATEGORIES.map((group) => <button key={group.id} type="button" className={styles.category} aria-pressed={!query && category === group.id} aria-label={locale === "ru" ? group.ru : group.en} title={locale === "ru" ? group.ru : group.en} onClick={() => { setCategory(group.id); setQuery(""); }}>{group.icon}</button>)}</div>
      <div className={styles.grid}>{visible.length ? visible.map((emoji, index) => <button key={`${emoji}-${index}`} type="button" className={styles.emoji} aria-label={`${l("Вставить", "Insert")} ${emoji}`} onClick={() => insert(emoji)}>{emoji}</button>) : <p className={styles.empty}>{l("Ничего не найдено", "No emoji found")}</p>}</div>
    </div>}
  </div>;
}
