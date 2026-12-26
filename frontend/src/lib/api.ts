import axios, { AxiosError, type InternalAxiosRequestConfig } from "axios";
import type {
  Title,
  PaginatedResponse,
  Chapter,
  User,
  Token,
  LibraryEntry,
  Comment,
  ChapterPages,
  ChapterSource,
  TitleSource,
  TitleTeam,
  LibraryStatus,
  CompactLibraryEntry,
  FavoriteState,
  RatingSummary,
  UserRating,
  CommentReactionState,
  ReadingHomeItem,
  NotificationFeed,
  ReadProgress,
  RelatedTitlesResponse,
  Review,
  AdminTeamMember,
  AdminUser,
  AmbiguousGroup,
  ChapterProviderInfo,
  SourceTitleCandidate,
  ExternalSearchSource,
  PublicExternalTitleCandidate,
  ExternalTitleCandidate,
  ExternalTitleDraft,
  Team,
  TeamLink,
  VocabularyEntry,
  VocabularyMatch,
  CatalogResponse,
  TeamTitleDraft,
  TeamRelease,
  TeamReleasePage,
  BugReportConfig,
  BugReportPayload,
  ExternalAccountsState,
  ExternalLinkStart,
  ExternalAccountProvider,
  PersonalProfileStats,
  ProfilePrivacy,
  PublicProfile,
  FriendItem,
  FriendRequests,
  FriendSummary,
  FriendSearchItem,
  FriendRelationshipState,
  FriendComparison,
  PublicLibraryPage,
  CollectionPage, CollectionSummary, CollectionDetail, CollectionVisibility, CollectionItem, ExternalCollectionImportSummary, MangaBuffBulkImportStatus,
  RecommendationPreferences, PersonalRecommendations,
  ModerationPage, ModerationTitle,
  AdminWallet, AdminLibraPackage, AdminLibraPackageCreate, AdminLibraPackageUpdate, AdminAvatarFrame, AdminAvatarFrameCreate, AdminAvatarFrameRenderer, WalletBalance, WalletHistory, ReadingRewardResult, AvatarFrameShop, LibraShop, LibraCheckout,
} from "@/types/types";

// The browser asks the origin it already has open, which is the only answer
// that is right from every device: an absolute origin is baked into the bundle
// by `next build`, so "http://localhost:8000" meant the visitor own machine,
// and the site worked on the host and nowhere else. nginx serves /api/ and the
// pages on one origin, so relative needs no CORS and no rebuild to move to a
// domain. NEXT_PUBLIC_API_URL stays for the case it was meant for: an API that
// really is somewhere else. Server-side rendering runs inside the network and
// has no origin to be relative to, so it still needs the internal address.
const baseURL =
  typeof window !== "undefined"
    ? process.env.NEXT_PUBLIC_API_URL || ""
    : process.env.API_URL_INTERNAL || process.env.NEXT_PUBLIC_API_URL || "http://localhost:8000";

const api = axios.create({
  baseURL,
  headers: { "Content-Type": "application/json" },
});

const ACCESS_TOKEN_KEY = "access_token";
const REFRESH_TOKEN_KEY = "refresh_token";
type RetriableRequest = InternalAxiosRequestConfig & { _authRetry?: boolean };
let refreshRequest: Promise<Token> | null = null;

function clearStoredSession() {
  if (typeof window === "undefined") return;
  localStorage.removeItem(ACCESS_TOKEN_KEY);
  localStorage.removeItem(REFRESH_TOKEN_KEY);
  window.dispatchEvent(new Event("auth:logout"));
}

// Attach token if available (только в браузере — localStorage недоступен при SSR)
api.interceptors.request.use((config) => {
  if (typeof window !== "undefined") {
    const token = localStorage.getItem(ACCESS_TOKEN_KEY);
    if (token) {
      config.headers.Authorization = `Bearer ${token}`;
    }
  }
  return config;
});

api.interceptors.response.use(
  (response) => response,
  async (error: AxiosError) => {
    const request = error.config as RetriableRequest | undefined;
    const isAuthEndpoint = request?.url?.includes("/api/users/login") || request?.url?.includes("/api/users/refresh");
    if (error.response?.status !== 401 || !request || request._authRetry || isAuthEndpoint || typeof window === "undefined") return Promise.reject(error);

    const refreshToken = localStorage.getItem(REFRESH_TOKEN_KEY);
    if (!refreshToken) {
      clearStoredSession();
      return Promise.reject(error);
    }
    request._authRetry = true;
    try {
      refreshRequest ??= axios.post<Token>(`${baseURL}/api/users/refresh`, { refresh_token: refreshToken })
        .then(({ data }) => {
          localStorage.setItem(ACCESS_TOKEN_KEY, data.access_token);
          localStorage.setItem(REFRESH_TOKEN_KEY, data.refresh_token);
          return data;
        })
        .finally(() => { refreshRequest = null; });
      const tokens = await refreshRequest;
      request.headers.Authorization = `Bearer ${tokens.access_token}`;
      return api(request);
    } catch (refreshError) {
      clearStoredSession();
      return Promise.reject(refreshError);
    }
  },
);

export default api;

// ─── Collections ───
type RawCollection = Omit<CollectionSummary, "can_edit" | "preview_titles"> & { is_owner?: boolean; covers?: string[]; items?: Array<{ title: Title; position: number; note?: string | null }> };
function normalizeCollection(raw: RawCollection): CollectionDetail { const items=(raw.items??[]).map(x=>({id:x.title.id,position:x.position,note:x.note,title:x.title}));return {...raw,can_edit:Boolean(raw.is_owner),preview_titles:(raw.covers??[]).map((cover_image,index)=>({id:index,title:"",cover_image})),items}; }
export async function fetchCollections(params: { q?: string; sort?: string; page?: number; page_size?: number } = {}): Promise<CollectionPage> { const { data } = await api.get("/api/collections", { params }); return {...data,items:data.items.map(normalizeCollection)}; }
export async function fetchCollection(slug: string): Promise<CollectionDetail> { const { data } = await api.get(`/api/collections/${encodeURIComponent(slug)}`); return normalizeCollection(data); }
export async function createCollection(payload: { name: string; description?: string; visibility: CollectionVisibility }): Promise<CollectionDetail> { const { data } = await api.post("/api/collections", payload); return normalizeCollection(data); }
export async function updateCollection(slug: string, payload: Partial<{ name: string; description: string; visibility: CollectionVisibility }>): Promise<CollectionDetail> { const { data } = await api.patch(`/api/collections/${encodeURIComponent(slug)}`, payload); return normalizeCollection(data); }
export async function deleteCollection(slug: string): Promise<void> { await api.delete(`/api/collections/${encodeURIComponent(slug)}`); }
export async function fetchMyCollections(kind: "created" | "saved"): Promise<CollectionPage> { const { data } = await api.get(`/api/collections/${kind === "created" ? "mine" : "saved"}`); return {...data,items:data.items.map(normalizeCollection)}; }
export async function fetchUserCollections(username: string): Promise<CollectionPage> { const { data } = await api.get(`/api/collections/profile/${encodeURIComponent(username)}`); return {...data,items:data.items.map(normalizeCollection)}; }
export async function fetchTitleCollections(titleId: number, pageSize = 6): Promise<CollectionPage> { const { data } = await api.get(`/api/collections/title/${titleId}`, { params: { page_size: pageSize } }); return {...data,items:data.items.map(normalizeCollection)}; }
export async function saveCollection(slug: string): Promise<void> { await api.post(`/api/collections/${encodeURIComponent(slug)}/save`); }
export async function unsaveCollection(slug: string): Promise<void> { await api.delete(`/api/collections/${encodeURIComponent(slug)}/save`); }
export async function addCollectionItem(slug: string, titleId: number, note = ""): Promise<CollectionItem> { const { data } = await api.post(`/api/collections/${encodeURIComponent(slug)}/items`, { title_id: titleId, note }); return data; }
export async function updateCollectionItem(slug: string, titleId: number, note: string): Promise<CollectionItem> { const { data } = await api.patch(`/api/collections/${encodeURIComponent(slug)}/items/${titleId}`, { note }); return {...data,id:data.title.id}; }
export async function removeCollectionItem(slug: string, titleId: number): Promise<void> { await api.delete(`/api/collections/${encodeURIComponent(slug)}/items/${titleId}`); }
export async function reorderCollectionItems(slug: string, titleIds: number[]): Promise<void> { await api.put(`/api/collections/${encodeURIComponent(slug)}/reorder`, { title_ids: titleIds }); }
export async function importRemangaCollections(): Promise<ExternalCollectionImportSummary> { const { data } = await api.post("/api/admin/collections/import/remanga"); return data; }
export async function importMangaDexCollection(url: string): Promise<ExternalCollectionImportSummary> { const { data } = await api.post("/api/admin/collections/import/mangadex", { url }); return data; }
export async function importMangaBuffCollection(url: string): Promise<ExternalCollectionImportSummary> { const { data } = await api.post("/api/admin/collections/import/mangabuff", { url }); return data; }
export async function importAllMangaBuffCollections(): Promise<MangaBuffBulkImportStatus> { const { data } = await api.post("/api/admin/collections/import/mangabuff/all"); return data; }
export async function fetchMangaBuffImportStatus(): Promise<MangaBuffBulkImportStatus> { const { data } = await api.get("/api/admin/collections/import/mangabuff/status"); return data; }

export async function fetchModerationTitles(params: { page?: number; status?: "all" | "quarantined" | "blocked" | "public"; q?: string } = {}): Promise<ModerationPage> {
  const { data } = await api.get("/api/admin/moderation/titles", { params });
  return data;
}

export async function moderateTitle(
  titleId: number,
  action: "approve" | "block" | "recheck" | "set_rating",
  contentRating?: ModerationTitle["content_rating"],
) {
  const { data } = await api.post(`/api/admin/moderation/titles/${titleId}`, {
    action,
    content_rating: contentRating,
  });
  return data;
}

export async function fetchModerationCover(titleId: number): Promise<Blob> {
  const { data } = await api.get(`/api/admin/moderation/titles/${titleId}/cover`, {
    responseType: "blob",
  });
  return data;
}

export async function fetchChapterProviders(): Promise<{ active: string; providers: ChapterProviderInfo[] }> {
  const { data } = await api.get("/api/admin/chapter-providers");
  return data;
}

export async function fetchSourceCandidates(provider: string, titleId: number, query?: string): Promise<SourceTitleCandidate[]> {
  const { data } = await api.get(`/api/admin/chapter-providers/${provider}/titles/${titleId}/candidates`, {
    params: query ? { query } : undefined,
  });
  return data.candidates;
}

export async function confirmSourceMapping(provider: string, titleId: number, sourceTitleId: string): Promise<void> {
  await api.put(`/api/admin/chapter-providers/${provider}/titles/${titleId}/mapping`, {
    source_title_id: sourceTitleId,
  });
}

export async function syncTitleFromProvider(provider: string, titleId: number): Promise<{ synced_chapters: number }> {
  const { data } = await api.post(`/api/admin/sync/titles/${titleId}/chapters`, undefined, {
    params: { provider },
  });
  return data;
}

// ─── Catalog ───

export interface CatalogParams {
  page?: number;
  limit?: number;
  type?: string;
  status?: string;
  sort?: string;
  order?: "asc" | "desc";
  year?: number;
  /** Genre slugs, all of them required unless `match` says otherwise. */
  genre?: string[];
  tag?: string[];
  /** Absolute under either match mode. */
  exclude_genre?: string[];
  exclude_tag?: string[];
  match?: VocabularyMatch;
  chapter_language?: string;
  /** @deprecated Use chapter_language. Kept for older API consumers. */
  title_language?: string;
  min_rating?: number;
  min_rating_count?: number;
  min_chapters?: number;
}

// FastAPI reads a repeated key (`genre=a&genre=b`); axios would otherwise
// send `genre[]=a`, which arrives as a parameter of a different name and
// silently drops the whole filter.
const repeatedKeys = { indexes: null } as const;

export async function fetchCatalog(params: CatalogParams): Promise<CatalogResponse> {
  const { data } = await api.get<CatalogResponse>("/api/catalog/", {
    params,
    paramsSerializer: repeatedKeys,
  });
  return data;
}

/**
 * How many titles the filter form currently in the sidebar would return.
 *
 * The reader is picking tags one at a time and cannot tell an AND of four
 * from an AND of five until they apply it and find nothing. One row is
 * fetched rather than none because `total` rides on the listing endpoint,
 * and it is cached server-side by filter signature, so repeating the same
 * question while the reader hesitates costs nothing.
 */
export async function fetchCatalogTotal(params: CatalogParams): Promise<number> {
  const { data } = await api.get<CatalogResponse>("/api/catalog/", {
    params: { ...params, page: 1, limit: 1 },
    paramsSerializer: repeatedKeys,
  });
  return data.total;
}

export async function fetchGenres(): Promise<VocabularyEntry[]> {
  const { data } = await api.get<VocabularyEntry[]>("/api/catalog/genres");
  return data;
}

export async function fetchPopular(limit = 12): Promise<PaginatedResponse<Title>> {
  const { data } = await api.get<PaginatedResponse<Title>>("/api/catalog/popular", { params: { limit } });
  return data;
}

export async function fetchNew(limit = 12): Promise<PaginatedResponse<Title>> {
  const { data } = await api.get<PaginatedResponse<Title>>("/api/catalog/new", { params: { limit } });
  return data;
}

export async function fetchTitle(id: number): Promise<Title> {
  const { data } = await api.get<Title>(`/api/catalog/${id}`);
  return data;
}

export async function fetchSimilarTitles(titleId: number): Promise<PaginatedResponse<Title>> {
  const { data } = await api.get<PaginatedResponse<Title>>(`/api/catalog/${titleId}/similar`);
  return data;
}

export async function fetchRelatedTitles(titleId: number): Promise<RelatedTitlesResponse> {
  const { data } = await api.get<RelatedTitlesResponse>(`/api/catalog/${titleId}/related`);
  return data;
}

export async function fetchTitleChapters(
  titleId: number,
  options: { forChapter?: number; source?: string } = {},
): Promise<Chapter[]> {
  // The API otherwise serves whichever source covers the most of the title.
  // `for_chapter` keeps the list on the source that published that chapter, so a
  // chapter never falls out of its own list; `source` is the reader's own pick.
  const params: Record<string, string | number> = {};
  if (options.forChapter !== undefined) params.for_chapter = options.forChapter;
  if (options.source) params.source = options.source;
  const { data } = await api.get<Chapter[]>(`/api/catalog/${titleId}/chapters`, {
    params: Object.keys(params).length ? params : undefined,
  });
  return data;
}

export async function requestTitleChapterRefresh(titleId: number): Promise<void> {
  await api.post(`/api/refresh/${titleId}/chapters`);
}

export async function fetchTitleSources(titleId: number): Promise<TitleSource[]> {
  const { data } = await api.get<TitleSource[]>(`/api/catalog/${titleId}/sources`);
  return data;
}

export async function fetchTitleTeams(titleId: number): Promise<TitleTeam[]> {
  const { data } = await api.get<TitleTeam[]>(`/api/catalog/${titleId}/teams`);
  return data;
}

export async function fetchChapterSources(titleId: number, chapterId: number): Promise<ChapterSource[]> {
  const { data } = await api.get<ChapterSource[]>(`/api/catalog/${titleId}/chapters/${chapterId}/sources`);
  return data;
}

/** What to read after `chapterId`, from another translation if this one ends. */
export async function fetchNextChapter(titleId: number, chapterId: number): Promise<Chapter | null> {
  const { data } = await api.get<Chapter | null>(`/api/catalog/${titleId}/chapters/${chapterId}/next`);
  return data ?? null;
}

export async function fetchChapterPages(chapterMangadexId: string): Promise<ChapterPages> {
  const { data } = await api.get<ChapterPages>(`/api/catalog/chapter/${chapterMangadexId}/pages`);
  return data;
}

export async function fetchSourceReleasePages(releaseId: number): Promise<ChapterPages> {
  const { data } = await api.get<ChapterPages>(`/api/catalog/release/${releaseId}/pages`);
  return data;
}

// ─── Search ───

export async function searchTitles(params: {
  q: string;
  type?: string;
  year?: number;
  genre?: string;
  page?: number;
  page_size?: number;
  signal?: AbortSignal;
}): Promise<PaginatedResponse<Title>> {
  const { signal, ...queryParams } = params;
  const { data } = await api.get<PaginatedResponse<Title>>("/api/search/", {
    params: queryParams,
    signal,
  });
  return data;
}

export async function searchTitleSuggestions(q: string, limit = 6, signal?: AbortSignal): Promise<Title[]> {
  const { data } = await api.get<PaginatedResponse<Title>>("/api/search/suggestions", {
    params: { q, limit },
    signal,
  });
  return data.items;
}

export async function fetchAmbiguousMwx(page = 1): Promise<{items: AmbiguousGroup[]; total: number; cards: number; page: number; limit: number}> {
  const { data } = await api.get("/api/admin/mwx/ambiguous", { params: { page } });
  return data;
}

export async function resolveAmbiguousGroup(candidateIds: number[], action: "link" | "create" | "skip", titleId?: number) {
  const { data } = await api.post("/api/admin/mwx/ambiguous/resolve", {
    candidate_ids: candidateIds, action, ...(titleId ? { title_id: titleId } : {}),
  });
  return data as { resolved: number[]; failed: { id: number; source_key: string; detail: string }[]; title_id: number | null };
}

export async function mergeTitles(keepId: number, dropId: number) {
  const { data } = await api.post("/api/admin/titles/merge", { keep_id: keepId, drop_id: dropId });
  return data as { kept: number; dropped: number; chapters_folded: number; queue_settled: number };
}

export async function mergeTitlesAndLink(keepId: number, dropId: number, candidateIds: number[]) {
  const { data } = await api.post("/api/admin/titles/merge-and-link", {
    keep_id: keepId,
    drop_id: dropId,
    candidate_ids: candidateIds,
  });
  return data as {
    kept: number;
    dropped: number;
    chapters_folded: number;
    queue_settled: number;
    resolved: number[];
    title_id: number;
  };
}

export async function fetchExternalSearchSources(): Promise<ExternalSearchSource[]> {
  const { data } = await api.get<{ items: ExternalSearchSource[] }>("/api/search/sources");
  return data.items;
}

export async function searchExternalTitles(source: string, q: string, signal?: AbortSignal): Promise<PublicExternalTitleCandidate[]> {
  const { data } = await api.get<{ items: PublicExternalTitleCandidate[] }>("/api/search/external", {
    params: { source, q }, signal,
  });
  return data.items;
}

export async function importExternalTitle(source: string, candidate: PublicExternalTitleCandidate): Promise<{ title_id: number }> {
  const { data } = await api.post<{ title_id: number }>("/api/search/external/import", {
    source, source_id: candidate.source_id, title: candidate.title, cover_url: candidate.cover_url,
  });
  return data;
}

// ─── Auth ───

export async function registerUser(payload: {
  username: string;
  email: string;
  password: string;
  terms_accepted: boolean;
  privacy_accepted: boolean;
}): Promise<User> {
  const { data } = await api.post<User>("/api/users/register", payload);
  return data;
}

export type LoginResult =
  | { status: "authenticated"; tokens: Token }
  | { status: "consent_required"; consentToken: string; documents: Record<"terms" | "privacy", string> };

export async function loginUser(username: string, password: string): Promise<LoginResult> {
  try {
    const { data } = await api.post<Token>(
      "/api/users/login",
      `username=${encodeURIComponent(username)}&password=${encodeURIComponent(password)}`,
      { headers: { "Content-Type": "application/x-www-form-urlencoded" } },
    );
    return { status: "authenticated", tokens: data };
  } catch (error) {
    if (axios.isAxiosError(error) && error.response?.status === 428) {
      const detail = error.response.data?.detail;
      if (
        detail?.code === "document_acceptance_required"
        && typeof detail.consent_token === "string"
        && typeof detail.documents?.terms === "string"
        && typeof detail.documents?.privacy === "string"
      ) {
        return {
          status: "consent_required",
          consentToken: detail.consent_token,
          documents: detail.documents,
        };
      }
    }
    throw error;
  }
}

export async function completeLegalConsent(consentToken: string): Promise<Token> {
  const { data } = await api.post<Token>("/api/users/consent", {
    consent_token: consentToken,
    terms_accepted: true,
    privacy_accepted: true,
  });
  return data;
}

export async function requestPasswordReset(email: string): Promise<{ detail: string }> {
  const { data } = await api.post<{ detail: string }>("/api/users/password-reset/request", { email });
  return data;
}

export async function confirmPasswordReset(token: string, password: string): Promise<{ detail: string }> {
  const { data } = await api.post<{ detail: string }>("/api/users/password-reset/confirm", { token, password });
  return data;
}

export async function fetchMe(): Promise<User> {
  const { data } = await api.get<User>("/api/users/me");
  return data;
}

export async function fetchRecommendationPreferences(): Promise<RecommendationPreferences> {
  const { data } = await api.get<RecommendationPreferences>("/api/recommendations/preferences");
  return data;
}

export async function updateRecommendationPreferences(genreIds: number[]): Promise<RecommendationPreferences> {
  const { data } = await api.put<RecommendationPreferences>("/api/recommendations/preferences", {
    genre_ids: genreIds,
    completed: true,
  });
  return data;
}

export async function fetchPersonalRecommendations(language: "ru" | "en", limit = 8): Promise<PersonalRecommendations> {
  const { data } = await api.get<PersonalRecommendations>("/api/recommendations/for-me", {
    // Bypass a max-age response cached by an older deployment. Redis still
    // caches the ranked row server-side, so this does not repeat heavy work.
    params: { language, limit, fresh: Date.now() },
  });
  return data;
}

export async function dismissPersonalRecommendation(titleId: number): Promise<void> {
  await api.put(`/api/recommendations/feedback/${titleId}`);
}

export async function fetchPersonalProfileStats(): Promise<PersonalProfileStats> {
  const { data } = await api.get<PersonalProfileStats>("/api/users/me/profile-stats");
  return data;
}

export async function fetchProfilePrivacy(): Promise<ProfilePrivacy> {
  const { data } = await api.get<ProfilePrivacy>("/api/users/me/profile-privacy");
  return data;
}

export async function updateProfilePrivacy(payload: ProfilePrivacy): Promise<ProfilePrivacy> {
  const { data } = await api.put<ProfilePrivacy>("/api/users/me/profile-privacy", payload);
  return data;
}

export async function fetchPublicProfile(username: string): Promise<PublicProfile> {
  const { data } = await api.get<PublicProfile>(`/api/users/public/${encodeURIComponent(username)}`);
  return data;
}

export async function fetchAvatarFrames(): Promise<AvatarFrameShop> {
  const { data } = await api.get<AvatarFrameShop>("/api/wallet/avatar-frames");
  return data;
}

export async function purchaseAvatarFrame(frame: AvatarFrameShop["items"][number]): Promise<AvatarFrameShop> {
  const { data } = await api.post<AvatarFrameShop>(`/api/wallet/avatar-frames/${encodeURIComponent(frame.slug)}/purchase`, {
    render_key: frame.render_key,
    render_version: frame.render_version,
    asset_hash: frame.asset_hash,
  });
  return data;
}

export async function equipAvatarFrame(slug: string | null): Promise<AvatarFrameShop> {
  const { data } = await api.put<AvatarFrameShop>("/api/wallet/avatar-frames/active", { slug });
  return data;
}

export async function fetchPublicLibrary(
  username: string,
  params: { status_filter?: LibraryStatus; page?: number; page_size?: number } = {},
): Promise<PublicLibraryPage> {
  const { data } = await api.get<PublicLibraryPage>(`/api/users/public/${encodeURIComponent(username)}/library`, { params });
  return data;
}

export async function uploadProfileAvatar(file: File): Promise<User> {
  const form = new FormData();
  form.append("file", file);
  const { data } = await api.post<User>("/api/users/me/avatar", form, multipart());
  return data;
}

export async function removeProfileAvatar(): Promise<User> {
  const { data } = await api.delete<User>("/api/users/me/avatar");
  return data;
}

// ─── Friends ───

export async function fetchFriends(): Promise<FriendItem[]> {
  const { data } = await api.get<FriendItem[]>("/api/friends");
  return data;
}

export async function fetchFriendRequests(): Promise<FriendRequests> {
  const { data } = await api.get<FriendRequests>("/api/friends/requests");
  return data;
}

export async function fetchFriendSummary(): Promise<FriendSummary> {
  const { data } = await api.get<FriendSummary>("/api/friends/summary");
  return data;
}

export async function searchReaders(q: string, signal?: AbortSignal): Promise<FriendSearchItem[]> {
  const { data } = await api.get<FriendSearchItem[]>("/api/friends/search", {
    params: { q, limit: 8 },
    signal,
  });
  return data;
}

export async function fetchFriendRelationship(username: string): Promise<FriendRelationshipState> {
  const { data } = await api.get<FriendRelationshipState>(`/api/friends/relationship/${encodeURIComponent(username)}`);
  return data;
}

export async function sendFriendRequest(username: string): Promise<FriendRelationshipState> {
  const { data } = await api.post<FriendRelationshipState>(`/api/friends/requests/${encodeURIComponent(username)}`);
  return data;
}

export async function acceptFriendRequest(username: string): Promise<FriendRelationshipState> {
  const { data } = await api.post<FriendRelationshipState>(`/api/friends/requests/${encodeURIComponent(username)}/accept`);
  return data;
}

export async function cancelFriendRequest(username: string): Promise<void> {
  await api.delete(`/api/friends/requests/${encodeURIComponent(username)}`);
}

export async function removeFriend(username: string): Promise<void> {
  await api.delete(`/api/friends/${encodeURIComponent(username)}`);
}

export async function fetchFriendComparison(username: string): Promise<FriendComparison> {
  const { data } = await api.get<FriendComparison>(`/api/friends/compare/${encodeURIComponent(username)}`);
  return data;
}

export async function fetchExternalAccounts(): Promise<ExternalAccountsState> {
  const { data } = await api.get<ExternalAccountsState>("/api/external-accounts/");
  return data;
}

export async function startTelegramAccountLink(): Promise<ExternalLinkStart> {
  const { data } = await api.post<ExternalLinkStart>("/api/external-accounts/telegram/start");
  return data;
}

export async function startVkAccountLink(): Promise<ExternalLinkStart> {
  const { data } = await api.post<ExternalLinkStart>("/api/external-accounts/vk/start");
  return data;
}

export async function unlinkExternalAccount(provider: ExternalAccountProvider): Promise<void> {
  await api.delete(`/api/external-accounts/${provider}`);
}

// ─── Library ───

export async function fetchLibrary(statusFilter?: string): Promise<LibraryEntry[]> {
  const params = statusFilter ? { status_filter: statusFilter } : {};
  const { data } = await api.get<LibraryEntry[]>("/api/library/", { params });
  return data;
}

export async function fetchLibraryState(): Promise<CompactLibraryEntry[]> {
  const { data } = await api.get<CompactLibraryEntry[]>("/api/library/state");
  return data;
}

export async function setLibraryTitleStatus(titleId: number, status: LibraryStatus): Promise<CompactLibraryEntry> {
  const { data } = await api.put<CompactLibraryEntry>(`/api/library/titles/${titleId}`, { status });
  return data;
}

export async function removeLibraryTitle(titleId: number): Promise<void> {
  await api.delete(`/api/library/titles/${titleId}`);
}

export async function fetchReadingHome(): Promise<ReadingHomeItem[]> {
  const { data } = await api.get<ReadingHomeItem[]>("/api/library/reading-home");
  return data;
}

export async function fetchReadProgress(titleId: number): Promise<ReadProgress> {
  const { data } = await api.get<ReadProgress>(`/api/library/progress/${titleId}`);
  return data;
}

// Progress is recorded against the logical chapter rather than one source's row
// for it, so opening chapter 42 anywhere marks chapter 42. `language` is what
// the reader had open, which the library uses to keep its reading language and
// its new-chapter baseline honest.
export async function markChapterRead(logicalChapterId: number, language?: string): Promise<void> {
  await api.post(`/api/library/progress/${logicalChapterId}`, null, {
    params: language ? { language } : undefined,
  });
}

export async function fetchWallet() {
  const { data } = await api.get<WalletBalance>("/api/wallet");
  return data;
}

export async function fetchWalletTransactions(offset = 0, limit = 20) {
  const { data } = await api.get<WalletHistory>("/api/wallet/transactions", {
    params: { offset, limit },
  });
  return data;
}

export async function fetchLibraShop() {
  const { data } = await api.get<LibraShop>("/api/wallet/shop");
  return data;
}

export async function createLibraPayment(packageSlug: string) {
  const { data } = await api.post<LibraCheckout>("/api/wallet/payments", { package_slug: packageSlug });
  return data;
}

export async function claimReadingReward(logicalChapterId: number) {
  const { data } = await api.post<ReadingRewardResult>(
    `/api/wallet/reading-rewards/${logicalChapterId}`,
  );
  return data;
}

export async function addToLibrary(payload: {
  title_id: number;
  status: LibraryStatus;
}): Promise<LibraryEntry> {
  const { data } = await api.post<LibraryEntry>("/api/library/", payload);
  return data;
}

export async function updateLibraryStatus(libraryId: number, status: LibraryStatus): Promise<LibraryEntry> {
  const { data } = await api.put<LibraryEntry>(`/api/library/${libraryId}`, { status });
  return data;
}

export async function removeFromLibrary(libraryId: number): Promise<void> {
  await api.delete(`/api/library/${libraryId}`);
}

export async function fetchFavorites(): Promise<Title[]> {
  const { data } = await api.get<Title[]>("/api/library/favorites");
  return data;
}

export async function fetchFavoriteState(titleId: number): Promise<FavoriteState> {
  const { data } = await api.get<FavoriteState>(`/api/library/favorites/${titleId}`);
  return data;
}

export async function addFavorite(titleId: number): Promise<FavoriteState> {
  const { data } = await api.put<FavoriteState>(`/api/library/favorites/${titleId}`);
  return data;
}

export async function removeFavorite(titleId: number): Promise<void> {
  await api.delete(`/api/library/favorites/${titleId}`);
}

// ─── Ratings ───

export async function fetchRatingSummary(titleId: number): Promise<RatingSummary> {
  const { data } = await api.get<RatingSummary>(`/api/ratings/${titleId}`);
  return data;
}

export async function fetchUserRating(titleId: number): Promise<UserRating> {
  const { data } = await api.get<UserRating>(`/api/ratings/user/${titleId}`);
  return data;
}

export async function rateTitle(titleId: number, score: number): Promise<RatingSummary> {
  const { data } = await api.post<RatingSummary>(`/api/ratings/${titleId}`, null, { params: { score } });
  return data;
}

// ─── Comments ───

export type CommentSort = "newest" | "popular";
export type CommentTarget = { type: "title"; id: number } | { type: "chapter"; id: number };

function commentPath(target: CommentTarget) {
  return target.type === "title"
    ? `/api/social/titles/${target.id}/comments`
    : `/api/social/chapters/${target.id}/comments`;
}

export async function fetchComments(titleId: number, sort: CommentSort = "newest"): Promise<Comment[]> {
  const { data } = await api.get<Comment[]>(`/api/social/titles/${titleId}/comments`, { params: { sort } });
  return data;
}

export async function fetchTargetComments(target: CommentTarget, sort: CommentSort = "newest"): Promise<Comment[]> {
  const { data } = await api.get<Comment[]>(commentPath(target), { params: { sort } });
  return data;
}

/**
 * How many comments a chapter has, without pulling the thread down with it.
 *
 * The reader draws the badge before anyone has opened the discussion, and
 * the thread itself is fetched lazily -- this is the only thing that can
 * put a number there in the meantime.
 */
export async function fetchChapterCommentCount(chapterId: number): Promise<number> {
  const { data } = await api.get<{ count: number }>(`/api/social/chapters/${chapterId}/comments/count`);
  return data.count;
}

export async function addComment(titleId: number, text: string): Promise<Comment> {
  return createComment({ type: "title", id: titleId }, { text });
}

export async function createComment(target: CommentTarget, payload: { text: string; parent_id?: number; is_spoiler?: boolean }): Promise<Comment> {
  const { data } = await api.post<Comment>(commentPath(target), payload);
  return data;
}

export async function editComment(commentId: number, payload: { text: string; is_spoiler: boolean }): Promise<Comment> {
  const { data } = await api.patch<Comment>(`/api/social/comments/${commentId}`, payload);
  return data;
}

export async function deleteComment(commentId: number): Promise<void> {
  await api.delete(`/api/social/comments/${commentId}`);
}

export async function reactToComment(commentId: number, value: 1 | -1): Promise<CommentReactionState> {
  const { data } = await api.put<CommentReactionState>(`/api/social/comments/${commentId}/reaction`, { value });
  return data;
}

export async function removeCommentReaction(commentId: number): Promise<void> {
  await api.delete(`/api/social/comments/${commentId}/reaction`);
}

// ─── Reviews ───

export type ReviewPayload = { heading?: string | null; body: string; is_spoiler: boolean };

export async function fetchReviews(titleId: number): Promise<Review[]> {
  const { data } = await api.get<Review[]>(`/api/social/titles/${titleId}/reviews`);
  return data;
}

export async function createReview(titleId: number, payload: ReviewPayload): Promise<Review> {
  const { data } = await api.post<Review>(`/api/social/titles/${titleId}/reviews`, payload);
  return data;
}

export async function updateReview(reviewId: number, payload: ReviewPayload): Promise<Review> {
  const { data } = await api.patch<Review>(`/api/social/reviews/${reviewId}`, payload);
  return data;
}

export async function deleteReview(reviewId: number): Promise<void> {
  await api.delete(`/api/social/reviews/${reviewId}`);
}

export async function toggleReviewLike(reviewId: number): Promise<{ review_id: number; liked: boolean; likes_count: number }> {
  const { data } = await api.put(`/api/social/reviews/${reviewId}/like`);
  return data;
}


// ─── Translation teams ───

/**
 * The instance sends application/json, which would leave a FormData body with
 * no multipart boundary and an unparseable request on the server. Clearing the
 * header lets axios derive the right one from the body.
 */
function multipart(onProgress?: (percent: number) => void) {
  return {
    headers: { "Content-Type": undefined },
    onUploadProgress: onProgress
      ? (event: { loaded: number; total?: number }) =>
          onProgress(event.total ? Math.round((event.loaded / event.total) * 100) : 0)
      : undefined,
  };
}

/**
 * Teams are created by hand, so every call here is administrator-only. They sit
 * with the rest of the team API rather than under the sync endpoints: what they
 * act on is a team, not a source.
 */
export async function searchUsers(query: string): Promise<AdminUser[]> {
  const { data } = await api.get<AdminUser[]>("/api/admin/users", { params: { q: query } });
  return data;
}

export async function fetchAdminWallet(
  userId: number,
  offset = 0,
  limit = 20,
): Promise<AdminWallet> {
  const { data } = await api.get<AdminWallet>(`/api/admin/wallet/users/${userId}`, {
    params: { offset, limit },
  });
  return data;
}

export async function grantAdminLibra(userId: number, amount: number, reason: string): Promise<AdminWallet> {
  const { data } = await api.post<AdminWallet>(`/api/admin/wallet/users/${userId}/grant`, { amount, reason });
  return data;
}

export async function fetchNotifications(): Promise<NotificationFeed> {
  const { data } = await api.get<NotificationFeed>("/api/notifications/");
  return data;
}

export async function markNotificationRead(id: string): Promise<void> {
  await api.post(`/api/notifications/${encodeURIComponent(id)}/read`);
}

export async function markAllNotificationsRead(): Promise<void> {
  await api.post("/api/notifications/read-all");
}

export async function fetchAdminLibraPackages(): Promise<AdminLibraPackage[]> {
  const { data } = await api.get<AdminLibraPackage[]>("/api/admin/libra-packages");
  return data;
}

export async function createAdminLibraPackage(payload: AdminLibraPackageCreate): Promise<AdminLibraPackage> {
  const { data } = await api.post<AdminLibraPackage>("/api/admin/libra-packages", payload);
  return data;
}

export async function updateAdminLibraPackage(slug: string, payload: AdminLibraPackageUpdate): Promise<AdminLibraPackage> {
  const { data } = await api.put<AdminLibraPackage>(`/api/admin/libra-packages/${encodeURIComponent(slug)}`, payload);
  return data;
}

export async function fetchAdminAvatarFrames(): Promise<AdminAvatarFrame[]> {
  const { data } = await api.get<AdminAvatarFrame[]>("/api/admin/avatar-frames");
  return data;
}

export async function fetchAdminAvatarFrameRenderers(): Promise<AdminAvatarFrameRenderer[]> {
  const { data } = await api.get<AdminAvatarFrameRenderer[]>("/api/admin/avatar-frame-renderers");
  return data;
}

export async function createAdminAvatarFrame(payload: AdminAvatarFrameCreate): Promise<AdminAvatarFrame> {
  const { data } = await api.post<AdminAvatarFrame>("/api/admin/avatar-frames", payload);
  return data;
}

export async function updateAdminAvatarFrame(slug: string, payload: Omit<AdminAvatarFrame, "slug" | "render_key" | "render_version" | "asset_hash">): Promise<AdminAvatarFrame> {
  const { data } = await api.put<AdminAvatarFrame>(`/api/admin/avatar-frames/${encodeURIComponent(slug)}`, payload);
  return data;
}

export async function createTeam(payload: {
  slug: string;
  name: string;
  owner_user_id: number;
}): Promise<Team> {
  const { data } = await api.post<Team>("/api/admin/teams", payload);
  return data;
}

export async function fetchTeamMembers(slug: string): Promise<AdminTeamMember[]> {
  const { data } = await api.get<AdminTeamMember[]>(`/api/admin/teams/${slug}/members`);
  return data;
}

export async function addTeamMember(
  slug: string,
  userId: number,
  role: AdminTeamMember["role"],
): Promise<void> {
  await api.post(`/api/admin/teams/${slug}/members`, { user_id: userId, role });
}

export async function removeTeamMember(slug: string, userId: number): Promise<void> {
  await api.delete(`/api/admin/teams/${slug}/members/${userId}`);
}

export async function setTeamVerified(slug: string, isVerified: boolean): Promise<void> {
  await api.patch(`/api/admin/teams/${slug}/verification`, { is_verified: isVerified });
}

export async function fetchTeams(page = 1): Promise<PaginatedResponse<Team>> {
  const { data } = await api.get<PaginatedResponse<Team>>("/api/teams", { params: { page } });
  return data;
}

export async function fetchTeam(slug: string): Promise<Team> {
  const { data } = await api.get<Team>(`/api/teams/${slug}`);
  return data;
}

export async function fetchTeamTitles(slug: string, page = 1, perPage = 24): Promise<PaginatedResponse<Title>> {
  const { data } = await api.get<PaginatedResponse<Title>>(`/api/teams/${slug}/titles`, {
    params: { page, per_page: perPage },
  });
  return data;
}

export async function updateTeam(slug: string, payload: { name?: string; description?: string }): Promise<Team> {
  const { data } = await api.patch<Team>(`/api/teams/${slug}`, payload);
  return data;
}

/** Replaces the whole set: the editor hands back the final list, not a diff. */
export async function replaceTeamLinks(
  slug: string,
  links: Array<{ kind: TeamLink["kind"]; url: string; label?: string | null }>,
): Promise<TeamLink[]> {
  const { data } = await api.put<TeamLink[]>(`/api/teams/${slug}/links`, links);
  return data;
}

export async function uploadTeamImage(
  slug: string,
  kind: "avatar" | "banner",
  file: File,
): Promise<{ avatar_url?: string; banner_url?: string }> {
  const form = new FormData();
  form.append("file", file);
  const { data } = await api.post(`/api/teams/${slug}/${kind}`, form, multipart());
  return data;
}

/**
 * Names an outside metadata catalogue knows for a work this site has never
 * carried. Metadata only: no chapter of anything is read from there.
 */
export async function lookupExternalTitles(slug: string, q: string): Promise<ExternalTitleCandidate[]> {
  const { data } = await api.get<{ items: ExternalTitleCandidate[] }>(
    `/api/teams/${slug}/titles/lookup`,
    { params: { q } },
  );
  return data.items;
}

export async function fetchExternalTitleDraft(slug: string, sourceId: string): Promise<ExternalTitleDraft> {
  const { data } = await api.get<ExternalTitleDraft>(`/api/teams/${slug}/titles/lookup/${sourceId}`);
  return data;
}

export async function createTeamTitle(slug: string, payload: TeamTitleDraft): Promise<Title> {
  const { data } = await api.post<Title>(`/api/teams/${slug}/titles`, payload);
  return data;
}

/**
 * A name for a title the catalogue never gave one in that language. Adding
 * only -- the server refuses to change a name that is already there.
 */
export async function addTeamTitleNames(
  slug: string,
  titleId: number,
  payload: { localized_titles: Record<string, string>; alt_titles: string[] },
): Promise<Title> {
  const { data } = await api.patch<Title>(`/api/teams/${slug}/titles/${titleId}/names`, payload);
  return data;
}

export async function fetchTeamReleases(
  slug: string,
  params: { title_id?: number; page?: number } = {},
): Promise<PaginatedResponse<TeamRelease>> {
  const { data } = await api.get<PaginatedResponse<TeamRelease>>(`/api/teams/${slug}/uploads`, { params });
  return data;
}

export type ChapterUploadPayload = {
  file: File;
  title_id: number;
  chapter_number: string;
  name?: string;
  language: string;
};

export async function uploadTeamChapter(
  slug: string,
  payload: ChapterUploadPayload,
  onProgress?: (percent: number) => void,
): Promise<{ release_id: number; pages_count: number }> {
  const form = new FormData();
  form.append("file", payload.file);
  form.append("title_id", String(payload.title_id));
  form.append("chapter_number", payload.chapter_number);
  form.append("language", payload.language);
  if (payload.name) form.append("name", payload.name);
  const { data } = await api.post(`/api/teams/${slug}/uploads`, form, multipart(onProgress));
  return data;
}

export async function updateTeamRelease(
  slug: string,
  releaseId: number,
  payload: {
    name?: string | null;
    chapter_number?: string;
    language?: string;
    is_available?: boolean;
  },
): Promise<TeamRelease> {
  const { data } = await api.patch<TeamRelease>(`/api/teams/${slug}/uploads/${releaseId}`, payload);
  return data;
}

export async function deleteTeamRelease(slug: string, releaseId: number): Promise<void> {
  await api.delete(`/api/teams/${slug}/uploads/${releaseId}`);
}

export async function fetchTeamReleasePages(slug: string, releaseId: number): Promise<TeamReleasePage[]> {
  const { data } = await api.get<TeamReleasePage[]>(`/api/teams/${slug}/uploads/${releaseId}/pages`);
  return data;
}

export async function addTeamReleasePages(
  slug: string,
  releaseId: number,
  files: File[],
  onProgress?: (percent: number) => void,
): Promise<TeamReleasePage[]> {
  const form = new FormData();
  files.forEach((file) => form.append("files", file));
  const { data } = await api.post<TeamReleasePage[]>(
    `/api/teams/${slug}/uploads/${releaseId}/pages`,
    form,
    multipart(onProgress),
  );
  return data;
}

/** Send every page id in the order the reader should see them. */
export async function reorderTeamReleasePages(
  slug: string,
  releaseId: number,
  pageIds: number[],
): Promise<TeamReleasePage[]> {
  const { data } = await api.patch<TeamReleasePage[]>(
    `/api/teams/${slug}/uploads/${releaseId}/pages/order`,
    { page_ids: pageIds },
  );
  return data;
}

export async function deleteTeamReleasePage(slug: string, releaseId: number, pageId: number): Promise<void> {
  await api.delete(`/api/teams/${slug}/uploads/${releaseId}/pages/${pageId}`);
}

// --- Bug reports ---

/** Whether the form is worth offering at all, and the limit it enforces. */
export async function fetchBugReportConfig(): Promise<BugReportConfig> {
  const { data } = await api.get<BugReportConfig>("/api/feedback/config");
  return data;
}

/** 202 means the report was accepted, not that Telegram has it: delivery
 *  happens after the answer, and there is nothing the reader could do about a
 *  failure there anyway. 429 is the per-address limit, 503 a bot that is either
 *  unconfigured or unreachable. */
export async function submitBugReport(payload: BugReportPayload): Promise<void> {
  await api.post("/api/feedback/bug", payload);
}

export async function fetchReadingStreak() {
  const { data } = await api.get<{
    current: number;
    best: number;
    today_index: number;
    week: boolean[];
  }>("/api/users/me/reading-streak");
  return data;
}

export async function fetchStreakLeaders(offset?: number) {
  const { data } = await api.get<Array<{
    username: string;
    place: number;
    avatar: string | null;
    days: number;
    is_me: boolean;
  }>>("/api/users/streak-leaders", { params: { offset } });
  return data;
}
