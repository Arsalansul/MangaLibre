export interface Title {
  id: number;
  mangadex_id: string;
  title: string;
  localized_titles: Record<string, string>;
  alt_titles: string[];
  description: string | null;
  cover_image: string | null;
  status: string | null;
  type: string | null;
  rating: number;
  rating_count: number;
  year: number | null;
  is_adult: boolean;
  genres: Genre[];
  authors: Author[];
}

export interface Genre {
  id: number;
  name: string;
  slug: string;
}

export interface Author {
  id: number;
  name: string;
  role: string | null;
}

export interface Chapter {
  id: number;
  mangadex_id: string;
  title_id: number;
  chapter_number: string;
  name: string | null;
  volume_number: string | null;
  translator: string | null;
  language: string;
  pages_count: number;
  external_url: string | null;
}

export interface PaginatedResponse<T> {
  total: number;
  items: T[];
}

export interface User {
  id: number;
  username: string;
  email: string;
  avatar: string | null;
  rating: number;
  is_active: boolean;
}

export interface Token {
  access_token: string;
  refresh_token: string;
  token_type: string;
}

export interface LibraryEntry {
  id: number;
  title_id: number;
  status: string;
  score: number | null;
  notes: string | null;
  title: Title;
}

export interface Comment {
  id: number;
  title_id: number;
  user_id: number;
  text: string;
  parent_id: number | null;
  likes_count: number;
  created_at: string;
  username: string;
}

export interface ChapterPages {
  pages: string[];
  total: number;
  chapter_id: string;
}

export type TitleStatus = "ongoing" | "completed" | "hiatus" | "cancelled";
export type LibraryStatus = "reading" | "completed" | "on_hold" | "dropped" | "plan_to_read";

export const TYPE_LABELS: Record<string, string> = {
  manga: "Манга",
  manhwa: "Манхва",
  manhua: "Маньхуа",
  oneshot: "Манга",
};

export const STATUS_LABELS: Record<string, string> = {
  ongoing: "Продолжается",
  completed: "Завершена",
  hiatus: "Пауза",
  cancelled: "Отменена",
};

export const LIBRARY_STATUS_LABELS: Record<string, string> = {
  reading: "Читаю",
  completed: "Прочитано",
  on_hold: "Отложено",
  dropped: "Брошено",
  plan_to_read: "Запланировано",
};
