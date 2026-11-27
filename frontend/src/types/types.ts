export type CollectionVisibility = "public" | "unlisted" | "private";

export interface CollectionOwner { username: string; avatar?: string | null }
export interface CollectionPreviewTitle { id: number; title: string; cover_image?: string | null }

export interface ModerationEvidence {
  field: string;
  term: string;
  excerpt: string;
}

export interface ModerationTitle {
  id: number;
  title: string;
  localized_titles: Record<string, string>;
  alt_titles: string[];
  description: string;
  cover_image: string | null;
  content_rating: "safe" | "mature" | "suggestive" | "explicit";
  content_rating_override: "safe" | "mature" | "suggestive" | "explicit" | null;
  moderation_status: "public" | "quarantined" | "blocked";
  moderation_reason: string | null;
  moderation_evidence: ModerationEvidence[];
  moderation_checked_at: string | null;
  moderation_override: boolean;
  genres: string[];
  sources: string[];
}

export interface ModerationPage {
  total: number;
  page: number;
  page_size: number;
  items: ModerationTitle[];
}
export interface CollectionSummary {
  id: number; slug: string; name: string; description: string; visibility: CollectionVisibility;
  item_count: number; save_count: number; is_saved: boolean; can_edit: boolean;
  owner: CollectionOwner; preview_titles: CollectionPreviewTitle[]; created_at: string; updated_at: string;
}
export interface CollectionItem { id: number; position: number; note?: string | null; title: Title }
export interface CollectionDetail extends CollectionSummary { items: CollectionItem[] }
export interface CollectionPage { items: CollectionSummary[]; total: number; page: number; page_size?: number; limit?: number }
export interface ExternalCollectionImportSummary { collections: number; titles: number; missing: number; ambiguous: number; skipped: number }
export interface MangaBuffBulkImportStatus extends ExternalCollectionImportSummary {
  state: "idle" | "running" | "complete" | "failed";
  page: number;
  pages: number;
  processed: number;
  error: string | null;
}

export interface Title {
  id: number;
  mangadex_id: string;
  title: string;
  localized_titles: Record<string, string>;
  alt_titles: string[];
  description: string | null;
  cover_image: string | null;
  artworks?: TitleArtwork[];
  status: string | null;
  type: string | null;
  rating: number;
  rating_count: number;
  rating_seed_source?: string | null;
  rating_seed_source_url?: string | null;
  year: number | null;
  content_rating: "safe" | "mature" | "suggestive" | "explicit";
  genres: Genre[];
  authors: Author[];
}

export interface Genre {
  id: number;
  name: string;
  slug: string;
  kind?: "genre" | "tag";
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
  published_at?: string | null;
  release_id?: number | null;
  source_key?: string | null;
  /** Which translation the row came from: a site key, or one value per team. */
  translation_key?: string | null;
  legacy_chapter_id?: number | null;
  logical_chapter_id?: number | null;
}

export interface ChapterSource {
  /** Null when this translation has not released the chapter being read. */
  chapter_id: number | null;
  source_key: string;
  source_name: string;
  language: string;
  name: string | null;
  translator: string | null;
  pages_count: number;
  external_url: string | null;
  translation_key: string;
  /** Set only for a team's own upload, which is the one we can link to. */
  team_slug: string | null;
  team_avatar_url: string | null;
  team_is_verified: boolean;
}

export interface TitleSource {
  source_key: string;
  source_name: string;
  language: string;
  chapters_count: number;
  refresh_pending: boolean;
  refresh_error: boolean;
  translation_key: string;
  team_slug: string | null;
  team_avatar_url: string | null;
  team_is_verified: boolean;
}

export interface PaginatedResponse<T> {
  total: number;
  items: T[];
}

/** One row of the catalogue vocabulary: a genre or a tag, in both languages. */
export interface VocabularyEntry {
  id: number;
  slug: string;
  /** Which of the two filter controls this row belongs to. */
  kind: "genre" | "tag";
  /** The spelling that founded the row. Prefer name_ru / name_en. */
  name: string;
  name_ru: string;
  name_en: string;
  /** How many titles wear it, for the number beside the option. */
  count: number;
}

/** How several selected labels combine. `all` narrows, `any` widens and ranks. */
export type VocabularyMatch = "all" | "any";

export interface CatalogResponse extends PaginatedResponse<Title> {
  /**
   * The canonical spelling of the genre filter the request actually got.
   * A link outlives the vocabulary it was written against, so `?genre=драма`
   * is answered and comes back here as `drama` -- letting the page replace
   * the dead spelling in its address bar rather than carry it onwards.
   */
  applied?: {
    genre: string[];
    tag: string[];
    exclude_genre: string[];
    exclude_tag: string[];
    match: VocabularyMatch;
  };
}

export interface User {
  id: number;
  username: string;
  email: string;
  avatar: string | null;
  active_avatar_frame: string | null;
  rating: number;
  is_active: boolean;
  is_admin: boolean;
  recommendation_onboarding_pending: boolean;
  // Membership is the whole "translator" role: a user who belongs to a team can
  // manage that team's uploads, and nobody else can. There is deliberately no
  // separate flag that could disagree with this list.
  teams: TeamMembership[];
}

export interface WalletBalance {
  balance: number;
  earned: number;
  purchased: number;
  bonus: number;
  daily_earned: number;
  daily_limit: number;
  rewards_enabled: boolean;
}

export interface WalletTransaction {
  id: number;
  kind: "reading_reward" | "payment" | "purchase" | "refund" | "bonus" | "adjustment";
  bucket: "earned" | "purchased" | "bonus" | "mixed";
  amount: number;
  entries: Array<{ bucket: "earned" | "purchased" | "bonus"; amount: number }>;
  balance_after: number;
  reference_type: string;
  reference_id: string;
  details: {
    title_id?: number;
    title?: string;
    chapter_number?: string;
    reason?: string;
  };
  created_at: string;
}

export interface WalletHistory {
  items: WalletTransaction[];
  total: number;
  offset: number;
  limit: number;
}

export interface LibraPackage {
  slug: string; name_ru: string; name_en: string; libra_amount: number; price_kopecks: number;
}

export interface TitleArtwork {
  id: number;
  source_key: string;
  source_image_id: string;
  image_url: string;
  kind: "poster";
  sort_order: number;
}
export interface AdminLibraPackage extends LibraPackage {
  is_active: boolean;
  sort_order: number;
  version: number;
}
export interface AdminLibraPackageCreate {
  slug: string;
  name_ru: string;
  name_en: string;
  libra_amount: number;
  price_kopecks: number;
  sort_order: number;
}
export type AdminLibraPackageUpdate = Omit<AdminLibraPackageCreate, "slug"> & { is_active: boolean; version: number };
export interface LibraShop { enabled: boolean; test_mode: boolean; packages: LibraPackage[]; }
export interface LibraPayment {
  id: number; package_slug: string; package_name: string; libra_amount: number;
  price_kopecks: number; currency: "RUB"; status: "pending" | "succeeded" | "canceled" | "refunded";
  test_mode: boolean; created_at: string; paid_at: string | null;
}
export interface LibraCheckout { payment: LibraPayment; payment_url: string; }

export interface AdminWallet {
  user_id: number;
  username: string;
  balance: number;
  earned: number;
  purchased: number;
  bonus: number;
  history: WalletHistory;
}

export interface ReadingRewardResult {
  awarded: boolean;
  amount: number;
  balance: number;
  daily_earned: number;
  daily_remaining: number;
  reason: "awarded" | "already_claimed" | "daily_limit" | "disabled" | "ineligible";
}

export interface RecommendationPreferences {
  genre_ids: number[];
  onboarding_pending: boolean;
}

export interface PersonalRecommendationItem {
  title: Title;
  reasons: string[];
}

export interface PersonalRecommendations {
  items: PersonalRecommendationItem[];
  personalized: boolean;
  needs_more_taste: boolean;
}

export interface PersonalProfileStats {
  summary: {
    chapters_read: number;
    titles_in_library: number;
    rated_titles: number;
    average_rating: number | null;
  };
  library_statuses: {
    reading: number;
    completed: number;
    on_hold: number;
    dropped: number;
    plan_to_read: number;
  };
  activity: Array<{ date: string; chapters_read: number }>;
  top_genres: Array<{
    id: number;
    slug: string;
    name: string;
    title_count: number;
    percent: number;
  }>;
}

export interface ProfilePrivacy {
  is_public: boolean;
  show_activity: boolean;
  show_library: boolean;
  show_ratings: boolean;
  show_genres: boolean;
}

export interface PublicProfile {
  username: string;
  avatar: string | null;
  avatar_frame: string | null;
  created_at: string;
  visibility: ProfilePrivacy;
  stats: PersonalProfileStats;
}

export interface AvatarFrameItem {
  slug: string;
  render_key: string;
  render_version: number;
  asset_hash: string | null;
  name_ru: string;
  name_en: string;
  description_ru: string;
  description_en: string;
  price: number;
  rarity: "common" | "rare" | "epic" | "legendary";
  owned: boolean;
  active: boolean;
}

export interface AvatarFrameShop {
  balance: number;
  active_frame: AvatarFrameItem["slug"] | null;
  items: AvatarFrameItem[];
}

export interface AdminAvatarFrame {
  slug: AvatarFrameItem["slug"];
  render_key: string;
  render_version: number;
  asset_hash: string | null;
  name_ru: string;
  name_en: string;
  description_ru: string;
  description_en: string;
  price: number;
  rarity: AvatarFrameItem["rarity"];
  status: "draft" | "active" | "archived";
  sort_order: number;
}

export interface AdminAvatarFrameRenderer {
  key: string;
  version: number;
  kind: "svg" | "raster";
  asset_hash: string | null;
  registered: boolean;
}

export interface AdminAvatarFrameCreate {
  render_key: string;
  name_ru: string;
  name_en: string;
  description_ru: string;
  description_en: string;
  price: number;
  rarity: AvatarFrameItem["rarity"];
  sort_order: number;
}

export type FriendRelationship = "none" | "outgoing" | "incoming" | "friends";

export interface FriendUserCard {
  username: string;
  avatar: string | null;
  avatar_frame: string | null;
  created_at: string;
  is_public: boolean;
  can_view_library: boolean;
}

export interface PublicLibraryTitle {
  id: number;
  title: string;
  cover_image: string | null;
  type: string | null;
  year: number | null;
}

export interface PublicLibraryEntry {
  title: PublicLibraryTitle;
  status: LibraryStatus;
}

export interface PublicLibraryPage {
  username: string;
  total: number;
  page: number;
  page_size: number;
  status_counts: Record<LibraryStatus, number>;
  items: PublicLibraryEntry[];
}

export interface FriendSnapshot {
  chapters_read: number | null;
  titles_in_library: number | null;
  average_rating: number | null;
  favorite_genre: string | null;
}

export interface FriendItem {
  user: FriendUserCard;
  friends_since: string;
  snapshot: FriendSnapshot;
}

export interface FriendRequestItem {
  user: FriendUserCard;
  requested_at: string;
}

export interface FriendRequests {
  incoming: FriendRequestItem[];
  outgoing: FriendRequestItem[];
}

export interface FriendSummary {
  friends_count: number;
  incoming_count: number;
  outgoing_count: number;
}

export interface FriendSearchItem {
  user: FriendUserCard;
  relationship: FriendRelationship;
}

export interface FriendRelationshipState {
  relationship: FriendRelationship;
  requested_at?: string | null;
  friends_since?: string | null;
}

export interface FriendComparisonSide {
  user: FriendUserCard;
  snapshot: FriendSnapshot | null;
}

export interface FriendComparison {
  me: FriendComparisonSide;
  friend: FriendComparisonSide;
  shared_titles: number | null;
  shared_genres: string[] | null;
}

export type ExternalAccountProvider = "telegram" | "vk";

export interface ExternalAccount {
  provider: ExternalAccountProvider;
  username: string | null;
  display_name: string | null;
  connected_at: string;
}

export interface ExternalAccountsState {
  accounts: ExternalAccount[];
  telegram_enabled: boolean;
  vk_enabled: boolean;
}

export interface ExternalLinkStart {
  url: string;
  expires_at: string;
}

// ─── Translation teams ───

export type TeamLinkKind = "boosty" | "patreon" | "telegram" | "discord" | "vk" | "site" | "other";

/** A team's own audience and income; the reason a team agrees to publish here. */
export interface TeamLink {
  kind: TeamLinkKind;
  url: string;
  label: string | null;
}

export interface TeamMembership {
  id: number;
  slug: string;
  name: string;
  role: "owner" | "editor";
}

/** A user as the administration screens see them: no e-mail, nothing private. */
export interface AdminUser {
  id: number;
  username: string;
  is_admin: boolean;
}

/** Who may upload as a team. Membership is the whole translator role. */
export interface AdminTeamMember {
  user_id: number;
  username: string;
  role: "owner" | "editor";
}

export interface Team {
  id: number;
  slug: string;
  name: string;
  description: string;
  avatar_url: string | null;
  banner_url: string | null;
  is_verified: boolean;
  links: TeamLink[];
  titles_count: number;
  chapters_count: number;
}

/**
 * A team whose own chapters sit on a title, as the title's page names it.
 *
 * Only teams hosting here. Every other source names its scanlator in a bare
 * string with no page of ours behind it, and a name that does not lead anywhere
 * is not what the team was promised.
 */
export interface TitleTeam {
  slug: string;
  name: string;
  avatar_url: string | null;
  is_verified: boolean;
  chapters_count: number;
}

/** One hit from the outside metadata catalogue, for a title this site lacks. */
export interface ExternalTitleCandidate {
  source: string;
  source_id: string;
  name: string;
  original_name: string;
  type: string;
  year: number | null;
  cover_url: string | null;
}

/**
 * A filled-in form rather than a title: the catalogue describes the work, not
 * the translation, so every field here is the team's to correct before it is
 * sent back as a TeamTitleDraft.
 */
export interface ExternalTitleDraft {
  source: string;
  source_id: string;
  title: string;
  localized_titles: Record<string, string>;
  alt_titles: string[];
  description: string;
  type: string;
  status: string;
  year: number | null;
  genres: string[];
  cover_url: string | null;
}

/** What a verified team posts to bring a title in. */
export interface TeamTitleDraft {
  title: string;
  localized_titles?: Record<string, string>;
  alt_titles?: string[];
  description?: string;
  type: string;
  status: string;
  year?: number | null;
  genres?: string[];
  is_adult?: boolean;
  source?: string | null;
  source_id?: string | null;
  cover_url?: string | null;
}

/** One uploaded chapter, as the owning team sees it in their own list. */
export interface TeamRelease {
  release_id: number;
  title_id: number;
  title_name: string;
  title_cover: string | null;
  chapter_number: string;
  volume_number: string | null;
  name: string | null;
  language: string;
  pages_count: number;
  is_available: boolean;
  created_at: string;
  updated_at: string;
}

export interface TeamReleasePage {
  id: number;
  position: number;
  url: string;
  width: number;
  height: number;
}

export interface ChapterProviderInfo {
  key: string;
  active: boolean;
  capabilities: {
    provides_pages: boolean;
    allows_embedding: boolean;
    allows_proxying: boolean;
    metadata_only: boolean;
    supported_languages: string[];
  };
}

export interface SourceTitleCandidate {
  source_title_id: string;
  title: string;
  cover_url: string | null;
  exact_title_match: boolean;
}

export interface AmbiguousTitleMatch {
  id: number;
  title: string;
  cover_image: string | null;
  authors: string[];
  year: number | null;
  status: string | null;
  description: string | null;
  score: number | null;
  signals: Record<string, string> | null;
  chapters: number;
  mapped_sources: Record<string, string>;
}
export interface AmbiguousMwxCandidate {
  id: number;
  source_key: string;
  source_title_id: string;
  catalog_title: string;
  cover_image: string | null;
  authors: string[];
  description: string | null;
  genres: string[];
  status: string | null;
  alt_titles: string[];
}
// Two of the group's own candidates that look like one work imported twice.
// Choosing between them is the wrong answer to the question; merging them is
// what removes the question.
export interface AmbiguousDuplicatePair {
  keep: number;
  drop: number;
  score: number;
  signals: Record<string, string>;
}
export interface AmbiguousGroup {
  key: string;
  title: string;
  sources: AmbiguousMwxCandidate[];
  matches: AmbiguousTitleMatch[];
  duplicates: AmbiguousDuplicatePair[];
}

export interface ExternalSearchSource {
  key: string;
  provider: "mangadex" | "mwx" | string;
  name: string;
  language: string;
  importable: boolean;
}

export interface PublicExternalTitleCandidate {
  source_id: string;
  title: string;
  cover_url: string | null;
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

export interface ReadingHomeItem {
  library_id: number;
  title: Title;
  reading_language: string;
  last_read_chapter: Chapter | null;
  continue_chapter: Chapter | null;
  last_read_at: string | null;
  new_chapters_count: number;
}

// Read chapters are named by the logical chapter, the identity every source
// shares, so a chapter read from one site is read whichever site served it.
export interface ReadProgress {
  title_id: number;
  read_logical_chapters: number[];
  total_read: number;
}

export interface FavoriteState {
  title_id: number;
  is_favorite: boolean;
}

export interface RatingSummary {
  title_id: number;
  average_score: number | null;
  total_votes: number;
  user_score?: number | null;
}

export interface UserRating {
  title_id: number;
  score: number | null;
}

export interface Comment {
  id: number;
  title_id: number | null;
  logical_chapter_id: number | null;
  user_id: number;
  text: string;
  parent_id: number | null;
  is_spoiler: boolean;
  is_deleted: boolean;
  likes_count: number;
  dislikes_count: number;
  score: number;
  my_reaction: 1 | -1 | null;
  edited_at: string | null;
  created_at: string;
  username: string;
  avatar: string | null;
  avatar_frame: string | null;
  replies: Comment[];
}

export interface CommentReactionState {
  comment_id: number;
  value: 1 | -1;
  likes_count: number;
  dislikes_count: number;
}

export interface RelatedTitle {
  relation_type: string;
  title: Title;
}

export interface RelatedTitlesResponse extends PaginatedResponse<RelatedTitle> {
  refresh_pending: boolean;
  retry_after_ms: number | null;
}

export interface Review {
  id: number;
  title_id: number;
  user_id: number | null;
  username: string;
  rating: number;
  heading: string | null;
  body: string;
  is_spoiler: boolean;
  likes_count: number;
  liked_by_me: boolean;
  is_deleted: boolean;
  edited_at: string | null;
  created_at: string;
}

export interface ChapterPages {
  pages: string[];
  total: number;
  chapter_id: string;
}

export type TitleStatus = "ongoing" | "completed" | "hiatus" | "cancelled";
export type LibraryStatus = "reading" | "completed" | "on_hold" | "dropped" | "plan_to_read";

export interface CompactLibraryEntry {
  id: number;
  title_id: number;
  status: LibraryStatus;
}

export interface NotificationItem {
  id: string;
  kind: "new_chapters" | "site_update";
  title: string;
  message: string;
  href: string;
  created_at: string;
  is_read: boolean;
  count: number;
  library_id: number | null;
  title_data: Title | null;
  first_chapter_number: string | null;
  latest_chapter_number: string | null;
}

export interface NotificationFeed {
  items: NotificationItem[];
  unread_count: number;
}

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

// --- Bug reports ---

export type BugReportCategory = "page" | "chapter" | "site" | "other";

/** Answered before the button is rendered: a deploy with no Telegram bot has a
 *  working site, not a button that fails when pressed. */
export interface BugReportConfig {
  enabled: boolean;
  max_length: number;
  categories: BugReportCategory[];
}

export interface BugReportPayload {
  description: string;
  category: BugReportCategory;
  contact?: string;
  page_url?: string;
  /** What the reader was looking at, in words, filled in by a page that knows
   *  — the reader sends the title, chapter, page and source. The URL names the
   *  same chapter as two ids, which is a lookup before triage can start. */
  context?: string;
  /** Honeypot. Always empty when a person filled the form. */
  website?: string;
}
