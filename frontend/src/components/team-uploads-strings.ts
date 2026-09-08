import { AxiosError } from "axios";

/**
 * `LANGUAGE_ORDER` in lib/chapter-language.ts is module-private, so the picker
 * repeats it here. Adding a language still means editing that one file first.
 */
export const UPLOAD_LANGUAGES = ["ru", "en", "ja", "ko", "zh"];

/**
 * "RU" is enough on a chapter chip next to a number, but a field asking a team
 * to type a name has to say which language it wants, in that language.
 */
export const NAME_LANGUAGE_LABELS: Record<string, string> = {
  ru: "Русский",
  en: "English",
  ja: "日本語",
  ko: "한국어",
  zh: "中文",
};

export const MAX_ARCHIVE_BYTES = 200 * 1024 * 1024;
export const MAX_AVATAR_BYTES = 1024 * 1024;
export const MAX_BANNER_BYTES = 2 * 1024 * 1024;
export const IMAGE_MIME = ["image/jpeg", "image/png", "image/webp"];

export function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} Б`;
  if (bytes < 1024 * 1024) return `${Math.round(bytes / 1024)} КБ`;
  return `${(bytes / (1024 * 1024)).toFixed(bytes < 10 * 1024 * 1024 ? 1 : 0)} МБ`;
}

export function plural(count: number, one: string, few: string, many: string): string {
  const mod100 = count % 100;
  if (mod100 >= 11 && mod100 <= 14) return many;
  const mod10 = count % 10;
  if (mod10 === 1) return one;
  if (mod10 >= 2 && mod10 <= 4) return few;
  return many;
}

function detailText(error: unknown): string {
  const data = (error as AxiosError<{ detail?: unknown }>)?.response?.data;
  const detail = typeof data === "object" && data ? (data as { detail?: unknown }).detail : undefined;
  if (typeof detail === "string") return detail;
  if (Array.isArray(detail)) return detail.map((item) => (typeof item === "string" ? item : JSON.stringify(item))).join(" ");
  return typeof data === "string" ? data : "";
}

/**
 * The backend picks its own wording; the screen must not leak it. Match on the
 * markers each rejection can only carry, and fall through to the generic text.
 */
function badFileName(detail: string): string | null {
  const named = detail.match(/[^\s"'`,:;()[\]]+\.(?:jpe?g|png|webp|gif|bmp|tiff?|avif|txt|pdf|zip|rar|[a-z0-9]{1,4})/i);
  return named ? named[0] : null;
}

export function uploadErrorMessage(error: unknown, chapterNumber = ""): string {
  const axiosError = error as AxiosError;
  const status = axiosError?.response?.status;
  if (!axiosError?.response) return "Соединение прервалось. Файл не загружен, попробуйте ещё раз.";
  if (status === 413) return "Архив больше 200 МБ. Разделите его или пережмите страницы.";
  if (status === 403 || status === 404) return "Нет доступа к этой команде.";

  const detail = detailText(error).toLowerCase();

  if (status === 409 || detail.includes("already exists") || detail.includes("уже есть")) {
    return `У команды уже есть глава ${chapterNumber} на этом языке. Измените номер или отредактируйте существующий релиз.`;
  }
  if (status === 400 || status === 422) {
    if (detail.includes("too large") || detail.includes("больше 200") || detail.includes("archive size")) {
      return "Архив больше 200 МБ. Разделите его или пережмите страницы.";
    }
    if (detail.includes("too many pages") || detail.includes("page limit") || detail.includes("500 page") || detail.includes("страниц больше")) {
      return "В архиве больше 500 страниц. Разделите его на две главы.";
    }
    if (detail.includes("no images") || detail.includes("no image") || detail.includes("empty archive") || detail.includes("нет изображ")) {
      return "В архиве нет изображений (.jpg, .png, .webp, .gif).";
    }
    if (detail.includes("not an image") || detail.includes("cannot identify") || detail.includes("pillow") || detail.includes("не изображ") || detail.includes("decode")) {
      const name = badFileName(detailText(error));
      return name
        ? `Файл ${name} не открывается как изображение. Уберите его из архива и попробуйте снова.`
        : "Один из файлов не открывается как изображение. Уберите его из архива и попробуйте снова.";
    }
    return "Не удалось прочитать архив. Нужен обычный .zip или .cbz без пароля.";
  }
  return "Не удалось загрузить главу. Попробуйте позже.";
}

/**
 * Unlike the upload endpoints, the title endpoints answer in wording written
 * for the team that will read it: which of the two things the 403 is about,
 * and which title the duplicate collided with. Pass that through, and fall
 * back only when the answer came from somewhere that does not write Russian.
 */
export function titleCreateErrorMessage(error: unknown): string {
  const axiosError = error as AxiosError;
  if (!axiosError?.response) return "Соединение прервалось. Тайтл не заведён.";
  const detail = detailText(error).trim();
  if (/[а-яё]/i.test(detail)) return detail;
  const status = axiosError.response.status;
  if (status === 403 || status === 404) return "Нет доступа к этой команде.";
  if (status >= 500) return "Справочник не отвечает. Попробуйте ещё раз или заполните поля вручную.";
  return "Не удалось завести тайтл. Попробуйте позже.";
}

/**
 * Same rule as the create screen: the endpoint answers in Russian written for
 * the team -- which language is taken, that there is nothing left to add -- so
 * pass that through and only invent wording where it did not.
 */
export function titleNamesErrorMessage(error: unknown): string {
  const axiosError = error as AxiosError;
  if (!axiosError?.response) return "Соединение прервалось. Название не сохранено.";
  const status = axiosError.response.status;
  const detail = detailText(error).trim();
  if ((status === 400 || status === 409) && /[а-яё]/i.test(detail)) return detail;
  if (status === 403) return "Названия тайтлов заводят проверенные команды. Напишите администратору.";
  if (status === 404) return "Нет доступа к этому тайтлу.";
  return "Не удалось сохранить название. Попробуйте позже.";
}

export function saveErrorMessage(error: unknown): string {
  const status = (error as AxiosError)?.response?.status;
  if (!(error as AxiosError)?.response) return "Соединение прервалось. Изменения не сохранены.";
  if (status === 403 || status === 404) return "Нет доступа к этой команде.";
  if (status === 409) return "Такая глава у команды уже есть. Измените номер.";
  if (status === 413) return "Файл слишком большой.";
  return "Не удалось сохранить. Попробуйте позже.";
}

export const LINK_KIND_LABELS: Record<string, string> = {
  boosty: "Boosty",
  patreon: "Patreon",
  telegram: "Telegram",
  discord: "Discord",
  vk: "ВКонтакте",
  site: "Сайт команды",
  other: "Другое",
};
