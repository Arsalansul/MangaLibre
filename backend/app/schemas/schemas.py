from pydantic import BaseModel, EmailStr, Field, field_validator
from typing import Optional, List, Literal
from datetime import datetime
import unicodedata

from app.services.cover_urls import public_cover_url


# --- Title Schemas ---

class GenreBase(BaseModel):
    name: str
    slug: str


class GenreResponse(GenreBase):
    id: int
    kind: Literal["genre", "tag"] = "tag"

    class Config:
        from_attributes = True


class AuthorBase(BaseModel):
    name: str
    role: Optional[str] = None


class AuthorResponse(AuthorBase):
    id: int

    class Config:
        from_attributes = True


class TitleCreate(BaseModel):
    mangadex_id: str
    title: str
    localized_titles: dict[str, str] = {}
    alt_titles: Optional[List[str]] = []
    available_chapter_languages: List[str] = Field(default_factory=list)
    chapter_count_hint: Optional[int] = None
    chapter_counts_by_language: dict[str, int] = Field(default_factory=dict)
    description: Optional[str] = None
    cover_image: Optional[str] = None
    status: Optional[str] = None
    type: Optional[str] = None
    rating: Optional[float] = 0.0
    year: Optional[int] = None
    content_rating: Literal["safe", "mature", "suggestive", "explicit"] = "safe"
    is_adult: bool = False
    genre_ids: Optional[List[int]] = []
    author_ids: Optional[List[int]] = []


class TitleUpdate(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None
    cover_image: Optional[str] = None
    status: Optional[str] = None
    rating: Optional[float] = None
    year: Optional[int] = None
    available_chapter_languages: Optional[List[str]] = None
    chapter_count_hint: Optional[int] = None
    chapter_counts_by_language: Optional[dict[str, int]] = None


class TitleResponse(BaseModel):
    id: int
    mangadex_id: str
    title: str
    localized_titles: dict[str, str] = {}
    alt_titles: List[str]
    available_chapter_languages: List[str] = Field(default_factory=list)
    chapter_count_hint: Optional[int] = None
    chapter_counts_by_language: dict[str, int] = Field(default_factory=dict)
    description: Optional[str]
    cover_image: Optional[str]
    status: Optional[str]
    type: Optional[str]
    rating: float
    rating_count: int
    rating_seed_source: Optional[str] = None
    rating_seed_source_url: Optional[str] = None
    year: Optional[int]
    content_rating: Literal["safe", "mature", "suggestive", "explicit"] = "safe"
    genres: List[GenreResponse] = []
    authors: List[AuthorResponse] = []

    @field_validator("chapter_counts_by_language", mode="before")
    @classmethod
    def normalize_missing_chapter_counts(cls, value):
        return value or {}

    @field_validator("content_rating", mode="before")
    @classmethod
    def normalize_missing_content_rating(cls, value):
        # ORM objects constructed in tests and rows read during a rolling
        # deployment can predate the startup backfill.
        return value or "safe"

    @field_validator("cover_image")
    @classmethod
    def absolute_cover(cls, value):
        """A cover gets the address a browser should fetch it from here rather
        than in the database, so changing the domain -- or deciding to stop
        borrowing MangaDex's bandwidth -- does not rewrite 89 000 rows. See
        services/cover_urls.py for the three shapes this has to handle.
        """
        return public_cover_url(value)

    class Config:
        from_attributes = True


class TitleArtworkResponse(BaseModel):
    id: int
    source_key: str
    source_image_id: str
    image_url: str
    kind: Literal["poster"]
    sort_order: int

    @field_validator("image_url")
    @classmethod
    def absolute_image_url(cls, value):
        return public_cover_url(value)

    class Config:
        from_attributes = True


class TitleDetailResponse(TitleResponse):
    artworks: List[TitleArtworkResponse] = Field(default_factory=list)


class AppliedVocabularyFilters(BaseModel):
    """The canonical spelling of the genre filter the request actually got.

    A catalogue link outlives the vocabulary it was written against: the merge
    deleted the row `?genre=драма` named and folded the one `?genre=yuri` did.
    Both still mean a genre we have, so the API answers them and says here
    which rows it used, letting the page replace the dead spelling in its
    address bar instead of carrying it to the next request.
    """

    genre: List[str] = []
    tag: List[str] = []
    exclude_genre: List[str] = []
    exclude_tag: List[str] = []
    match: str = "all"


class TitleListResponse(BaseModel):
    total: int
    items: List[TitleResponse]
    # Absent on the endpoints that take no genre filter at all.
    applied: Optional[AppliedVocabularyFilters] = None


class SitemapTitleResponse(BaseModel):
    id: int
    updated_at: Optional[datetime] = None


class RelatedTitleItem(BaseModel):
    relation_type: str
    title: TitleResponse


class RelatedTitleListResponse(BaseModel):
    total: int
    items: List[RelatedTitleItem]
    refresh_pending: bool = False
    retry_after_ms: Optional[int] = None


# --- Chapter Schemas ---

class ChapterCreate(BaseModel):
    mangadex_id: str
    title_id: int
    chapter_number: str
    volume_number: Optional[str] = None
    translator: Optional[str] = None
    language: str = "ru"
    pages_count: int = 0
    hash: Optional[str] = None
    external_url: Optional[str] = None


class ChapterResponse(BaseModel):
    id: int
    mangadex_id: str
    title_id: int
    chapter_number: str
    name: Optional[str] = None
    volume_number: Optional[str]
    translator: Optional[str]
    language: str
    pages_count: int
    external_url: Optional[str] = None
    published_at: Optional[datetime] = None
    # Source-neutral identifiers. `mangadex_id` remains for compatibility with
    # existing clients and contains the provider's chapter ID for new releases.
    release_id: Optional[int] = None
    source_key: Optional[str] = None
    # Which translation this row belongs to. Equal to `source_key` for every
    # site we fetch from, and one value per team for chapters hosted here.
    translation_key: Optional[str] = None
    legacy_chapter_id: Optional[int] = None
    logical_chapter_id: Optional[int] = None

    class Config:
        from_attributes = True


class ChapterSourceResponse(BaseModel):
    """One translation of the title, and where the open chapter sits in it.

    `chapter_id` is what the reader navigates to, so switching translation never
    needs a second lookup to find the matching release. It is None for a
    translation that has not released this chapter: such a row is shown
    unavailable rather than dropped, because the one a reader deliberately chose
    disappearing from the picker reads as the team being gone.
    """

    chapter_id: Optional[int] = None
    source_key: str
    source_name: str
    language: str
    name: Optional[str] = None
    translator: Optional[str] = None
    pages_count: int = 0
    external_url: Optional[str] = None
    translation_key: str = ""
    # Set only when the translation is a team's own upload. An external source
    # names its scanlator in a string with no page of ours behind it; a team has
    # one, and a reader who liked the translation should be able to reach it.
    team_slug: Optional[str] = None
    team_avatar_url: Optional[str] = None
    team_is_verified: bool = False


class TitleSourceResponse(BaseModel):
    """One source that publishes a title, for the chapter list's source picker.

    `chapters_count` is what makes the choice informed: a source holding 12
    chapters and one holding 1191 are not interchangeable, and the number says
    so before the reader switches.
    """

    source_key: str
    source_name: str
    language: str
    chapters_count: int
    refresh_pending: bool = False
    refresh_error: bool = False
    translation_key: str = ""
    team_slug: Optional[str] = None
    team_avatar_url: Optional[str] = None
    team_is_verified: bool = False


class TitleTeamResponse(BaseModel):
    """A team whose own chapters are on this title.

    Only teams hosting here: an external source names its scanlator in a string
    and there is no page of ours to send a reader to. A team that uploaded its
    work to this site has one, and the whole bargain it agreed to was that
    readers would find their way to it.
    """

    slug: str
    name: str
    avatar_url: Optional[str] = None
    is_verified: bool = False
    chapters_count: int = 0


# --- User Schemas ---

class UserBase(BaseModel):
    username: str = Field(min_length=3, max_length=32)
    email: EmailStr

    @field_validator("username")
    @classmethod
    def validate_username(cls, value: str) -> str:
        value = value.strip()
        if not value or any(not (char.isalnum() or char in "_.-") for char in value):
            raise ValueError("Имя может содержать только буквы, цифры, _, . и -")
        return value

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: EmailStr) -> str:
        return str(value).strip().lower()


class UserCreate(UserBase):
    password: str = Field(min_length=8, max_length=128)
    terms_accepted: Literal[True]
    privacy_accepted: Literal[True]

    @field_validator("password")
    @classmethod
    def validate_password(cls, value: str) -> str:
        if len(value.encode("utf-8")) > 72:
            raise ValueError("Пароль не должен превышать 72 байта")
        if value.isspace():
            raise ValueError("Пароль не может состоять только из пробелов")
        return value


class UserUpdate(BaseModel):
    username: Optional[str] = Field(default=None, min_length=3, max_length=32)
    email: Optional[EmailStr] = None

    @field_validator("username")
    @classmethod
    def validate_username(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        value = value.strip()
        if any(not (char.isalnum() or char in "_.-") for char in value):
            raise ValueError("Имя может содержать только буквы, цифры, _, . и -")
        return value

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: Optional[EmailStr]) -> Optional[str]:
        return str(value).strip().lower() if value is not None else None


class UserResponse(UserBase):
    id: int
    avatar: Optional[str]
    active_avatar_frame: Optional[str] = None
    rating: int
    is_active: bool
    is_admin: bool
    recommendation_onboarding_pending: bool = False
    # Membership is the only marker of a translator account, so the header
    # decides whether to show the uploads entry point from this list.
    teams: List["TeamMembershipResponse"] = Field(default_factory=list)

    class Config:
        from_attributes = True


class WalletBalanceResponse(BaseModel):
    balance: int
    earned: int
    purchased: int
    bonus: int
    daily_earned: int
    daily_limit: int
    rewards_enabled: bool


class WalletTransactionResponse(BaseModel):
    id: int
    kind: str
    bucket: str
    amount: int
    entries: List[dict]
    balance_after: int
    reference_type: str
    reference_id: str
    details: dict
    created_at: datetime


class WalletHistoryResponse(BaseModel):
    items: List[WalletTransactionResponse]
    total: int
    offset: int
    limit: int


class LibraPackageResponse(BaseModel):
    slug: str
    name_ru: str
    name_en: str
    libra_amount: int
    price_kopecks: int


class AdminLibraPackageResponse(LibraPackageResponse):
    is_active: bool
    sort_order: int
    version: int


class AdminLibraPackageCreate(BaseModel):
    slug: str = Field(min_length=1, max_length=48, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
    name_ru: str = Field(min_length=1, max_length=120)
    name_en: str = Field(min_length=1, max_length=120)
    libra_amount: int = Field(ge=1, le=10_000_000)
    price_kopecks: int = Field(ge=1, le=100_000_000)
    sort_order: int = Field(default=0, ge=-100_000, le=100_000)

    @field_validator("name_ru", "name_en")
    @classmethod
    def trim_package_name(cls, value: str) -> str:
        if any(unicodedata.category(char).startswith("C") for char in value):
            raise ValueError("name must not contain control characters")
        value = " ".join(value.split())
        if not value:
            raise ValueError("name must not be blank")
        return value

    class Config:
        extra = "forbid"


class AdminLibraPackageUpdate(BaseModel):
    name_ru: str = Field(min_length=1, max_length=120)
    name_en: str = Field(min_length=1, max_length=120)
    libra_amount: int = Field(ge=1, le=10_000_000)
    price_kopecks: int = Field(ge=1, le=100_000_000)
    is_active: bool
    sort_order: int = Field(ge=-100_000, le=100_000)
    version: int = Field(ge=1)

    @field_validator("name_ru", "name_en")
    @classmethod
    def trim_updated_package_name(cls, value: str) -> str:
        if any(unicodedata.category(char).startswith("C") for char in value):
            raise ValueError("name must not contain control characters")
        value = " ".join(value.split())
        if not value:
            raise ValueError("name must not be blank")
        return value

    class Config:
        extra = "forbid"


class LibraShopResponse(BaseModel):
    enabled: bool
    test_mode: bool
    packages: List[LibraPackageResponse]


class LibraCheckoutRequest(BaseModel):
    package_slug: str = Field(min_length=1, max_length=48)


class LibraPaymentResponse(BaseModel):
    id: int
    package_slug: str
    package_name: str
    libra_amount: int
    price_kopecks: int
    currency: str
    status: Literal["pending", "succeeded", "canceled", "refunded"]
    test_mode: bool
    created_at: datetime
    paid_at: Optional[datetime] = None


class LibraCheckoutResponse(BaseModel):
    payment: LibraPaymentResponse
    payment_url: str


class AdminWalletResponse(BaseModel):
    user_id: int
    username: str
    balance: int
    earned: int
    purchased: int
    bonus: int
    history: WalletHistoryResponse


class AdminWalletGrantRequest(BaseModel):
    amount: int = Field(ge=1, le=10000)
    reason: str = Field(min_length=3, max_length=240)

    @field_validator("reason")
    @classmethod
    def normalize_reason(cls, value: str) -> str:
        value = value.strip()
        if len(value) < 3:
            raise ValueError("reason must contain at least 3 non-whitespace characters")
        return value


class ReadingRewardResponse(BaseModel):
    awarded: bool
    amount: int
    balance: int
    daily_earned: int
    daily_remaining: int
    reason: Literal["awarded", "already_claimed", "daily_limit", "disabled", "ineligible"]


class AvatarFrameItemResponse(BaseModel):
    slug: str
    render_key: str
    render_version: int
    asset_hash: Optional[str] = None
    name_ru: str
    name_en: str
    description_ru: str
    description_en: str
    price: int
    rarity: Literal["common", "rare", "epic", "legendary"]
    owned: bool
    active: bool


class AvatarFrameShopResponse(BaseModel):
    balance: int
    active_frame: Optional[str] = None
    items: List[AvatarFrameItemResponse]


class AvatarFrameEquipRequest(BaseModel):
    slug: Optional[str] = None


class AvatarFramePurchaseRequest(BaseModel):
    render_key: str = Field(min_length=1, max_length=48)
    render_version: int = Field(ge=1)
    asset_hash: Optional[str] = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class AdminAvatarFrameResponse(BaseModel):
    slug: str
    render_key: str
    render_version: int
    asset_hash: Optional[str] = None
    name_ru: str
    name_en: str
    description_ru: str
    description_en: str
    price: int
    rarity: Literal["common", "rare", "epic", "legendary"]
    status: Literal["draft", "active", "archived"]
    sort_order: int


class AdminAvatarFrameUpdate(BaseModel):
    name_ru: str = Field(min_length=1, max_length=120)
    name_en: str = Field(min_length=1, max_length=120)
    description_ru: str = Field(max_length=1000)
    description_en: str = Field(max_length=1000)
    price: int = Field(ge=0, le=1_000_000)
    rarity: Literal["common", "rare", "epic", "legendary"]
    status: Literal["draft", "active", "archived"]
    sort_order: int = Field(ge=-100_000, le=100_000)

    @field_validator("name_ru", "name_en")
    @classmethod
    def nonempty_trimmed_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("name must not be blank")
        return value

    class Config:
        extra = "forbid"


class AdminAvatarFrameCreate(BaseModel):
    render_key: str = Field(min_length=1, max_length=48, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$")
    name_ru: str = Field(min_length=1, max_length=120)
    name_en: str = Field(min_length=1, max_length=120)
    description_ru: str = Field(default="", max_length=1000)
    description_en: str = Field(default="", max_length=1000)
    price: int = Field(default=0, ge=0, le=1_000_000)
    rarity: Literal["common", "rare", "epic", "legendary"] = "common"
    sort_order: int = Field(default=0, ge=-100_000, le=100_000)

    @field_validator("name_ru", "name_en")
    @classmethod
    def nonempty_create_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("name must not be blank")
        return value

    class Config:
        extra = "forbid"


class AdminAvatarFrameRendererResponse(BaseModel):
    key: str
    version: int
    kind: Literal["svg", "raster"]
    asset_hash: Optional[str] = None
    registered: bool


class RecommendationPreferenceUpdate(BaseModel):
    genre_ids: List[int] = Field(default_factory=list, max_length=12)
    completed: bool = True

    @field_validator("genre_ids")
    @classmethod
    def unique_positive_ids(cls, value: List[int]) -> List[int]:
        if any(item <= 0 for item in value):
            raise ValueError("Некорректный идентификатор жанра")
        if len(set(value)) != len(value):
            raise ValueError("Жанры не должны повторяться")
        return value


class RecommendationPreferenceResponse(BaseModel):
    genre_ids: List[int]
    onboarding_pending: bool


class PersonalRecommendationItem(BaseModel):
    title: TitleResponse
    reasons: List[str]


class PersonalRecommendationResponse(BaseModel):
    items: List[PersonalRecommendationItem]
    personalized: bool
    needs_more_taste: bool


class ProfileStatsSummary(BaseModel):
    chapters_read: int
    titles_in_library: int
    rated_titles: int
    average_rating: Optional[float] = None


class ProfileActivityDay(BaseModel):
    date: str
    chapters_read: int


class ProfileGenreStat(BaseModel):
    id: int
    slug: str
    name: str
    title_count: int
    percent: float


class ReadingStreakResponse(BaseModel):
    current: int
    best: int
    today_index: int
    week: list[bool]


class PersonalProfileStatsResponse(BaseModel):
    summary: ProfileStatsSummary
    library_statuses: dict[str, int]
    activity: List[ProfileActivityDay]
    top_genres: List[ProfileGenreStat]


class ProfilePrivacyResponse(BaseModel):
    is_public: bool
    show_activity: bool
    show_library: bool
    show_ratings: bool
    show_genres: bool


class ProfilePrivacyUpdate(ProfilePrivacyResponse):
    pass


class PublicProfileResponse(BaseModel):
    username: str
    avatar: Optional[str] = None
    avatar_frame: Optional[str] = None
    created_at: datetime
    visibility: ProfilePrivacyResponse
    stats: PersonalProfileStatsResponse


class PublicLibraryTitle(BaseModel):
    id: int
    title: str
    cover_image: Optional[str] = None
    type: Optional[str] = None
    year: Optional[int] = None

    @field_validator("cover_image")
    @classmethod
    def absolute_cover(cls, value):
        return public_cover_url(value)

    class Config:
        from_attributes = True


class PublicLibraryItem(BaseModel):
    title: PublicLibraryTitle
    status: str


class PublicLibraryResponse(BaseModel):
    username: str
    total: int
    page: int
    page_size: int
    status_counts: dict[str, int]
    items: List[PublicLibraryItem] = Field(default_factory=list)


# --- User collections ---

CollectionVisibility = Literal["public", "unlisted", "private"]


class CollectionCreate(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    description: str = Field(default="", max_length=4000)
    visibility: CollectionVisibility = "private"

    @field_validator("name")
    @classmethod
    def clean_collection_name(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("Название коллекции не может быть пустым")
        return value


class CollectionUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    description: Optional[str] = Field(default=None, max_length=4000)
    visibility: Optional[CollectionVisibility] = None

    @field_validator("name")
    @classmethod
    def clean_collection_update_name(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        value = value.strip()
        if not value:
            raise ValueError("Название коллекции не может быть пустым")
        return value


class CollectionItemCreate(BaseModel):
    title_id: int = Field(gt=0)
    note: str = Field(default="", max_length=2000)


class CollectionItemUpdate(BaseModel):
    note: str = Field(max_length=2000)


class CollectionReorder(BaseModel):
    title_ids: List[int] = Field(min_length=1, max_length=100)


class CollectionTitleCard(BaseModel):
    id: int
    title: str
    localized_titles: dict[str, str] = Field(default_factory=dict)
    cover_image: Optional[str] = None
    type: Optional[str] = None
    year: Optional[int] = None

    @field_validator("cover_image")
    @classmethod
    def collection_cover(cls, value):
        return public_cover_url(value)


class CollectionItemResponse(BaseModel):
    title: CollectionTitleCard
    position: int
    note: str


class CollectionOwner(BaseModel):
    username: str
    avatar: Optional[str] = None


class CollectionResponse(BaseModel):
    id: int
    slug: str
    name: str
    description: str
    visibility: CollectionVisibility
    source_key: Optional[str] = None
    source_url: Optional[str] = None
    synced_at: Optional[datetime] = None
    owner: CollectionOwner
    item_count: int
    save_count: int
    is_saved: bool = False
    is_owner: bool = False
    covers: List[str] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime
    items: List[CollectionItemResponse] = Field(default_factory=list)


class CollectionListResponse(BaseModel):
    total: int
    page: int
    page_size: int
    items: List[CollectionResponse] = Field(default_factory=list)


class CollectionReportCreate(BaseModel):
    reason: Literal["spam", "abuse", "copyright", "spoilers", "other"]
    details: str = Field(default="", max_length=2000)


class FriendUserCard(BaseModel):
    username: str
    avatar: Optional[str] = None
    avatar_frame: Optional[str] = None
    created_at: datetime
    is_public: bool
    can_view_library: bool


class FriendReadingSnapshot(BaseModel):
    chapters_read: Optional[int] = None
    titles_in_library: Optional[int] = None
    average_rating: Optional[float] = None
    favorite_genre: Optional[str] = None


class FriendItem(BaseModel):
    user: FriendUserCard
    friends_since: datetime
    snapshot: FriendReadingSnapshot


class FriendRequestItem(BaseModel):
    user: FriendUserCard
    requested_at: datetime


class FriendRequestsResponse(BaseModel):
    incoming: List[FriendRequestItem] = Field(default_factory=list)
    outgoing: List[FriendRequestItem] = Field(default_factory=list)


class FriendsSummaryResponse(BaseModel):
    friends_count: int
    incoming_count: int
    outgoing_count: int


class FriendRelationshipResponse(BaseModel):
    relationship: str
    requested_at: Optional[datetime] = None
    friends_since: Optional[datetime] = None


class FriendSearchItem(BaseModel):
    user: FriendUserCard
    relationship: str


class FriendCompareSide(BaseModel):
    user: FriendUserCard
    snapshot: FriendReadingSnapshot


class FriendCompareResponse(BaseModel):
    me: FriendCompareSide
    friend: FriendCompareSide
    shared_titles: Optional[int] = None
    shared_genres: Optional[List[str]] = None


class ExternalAccountResponse(BaseModel):
    provider: str
    username: Optional[str] = None
    display_name: Optional[str] = None
    connected_at: datetime


class ExternalAccountsResponse(BaseModel):
    accounts: List[ExternalAccountResponse] = Field(default_factory=list)
    telegram_enabled: bool = False
    vk_enabled: bool = False


class ExternalLinkStartResponse(BaseModel):
    url: str
    expires_at: datetime


class Token(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"


class ConsentCompletion(BaseModel):
    consent_token: str = Field(min_length=1)
    terms_accepted: Literal[True]
    privacy_accepted: Literal[True]


class RefreshTokenRequest(BaseModel):
    refresh_token: str = Field(min_length=1)


class PasswordResetRequest(BaseModel):
    email: EmailStr

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: EmailStr) -> str:
        return str(value).strip().lower()


class PasswordResetConfirm(BaseModel):
    token: str = Field(min_length=32, max_length=256)
    password: str = Field(min_length=8, max_length=128)

    @field_validator("password")
    @classmethod
    def validate_password(cls, value: str) -> str:
        if len(value.encode("utf-8")) > 72:
            raise ValueError("Пароль не должен превышать 72 байта")
        if value.isspace():
            raise ValueError("Пароль не может состоять только из пробелов")
        return value


# --- Library Schemas ---

class LibraryCreate(BaseModel):
    title_id: int
    status: str = "reading"
    score: Optional[int] = None
    notes: Optional[str] = None


class LibraryUpdate(BaseModel):
    status: Optional[str] = None
    score: Optional[int] = None
    notes: Optional[str] = None
    reading_language: Optional[str] = Field(default=None, pattern=r"^[a-z]{2,3}(?:-[a-z]{2,4})?$")


class LibraryStatusUpdate(BaseModel):
    status: Literal["reading", "completed", "on_hold", "dropped", "plan_to_read"]


class CompactLibraryResponse(BaseModel):
    id: int
    title_id: int
    status: Literal["reading", "completed", "on_hold", "dropped", "plan_to_read"]

    class Config:
        from_attributes = True


class LibraryResponse(BaseModel):
    id: int
    title_id: int
    status: str
    score: Optional[int]
    notes: Optional[str]
    reading_language: str = "ru"
    title: TitleResponse

    class Config:
        from_attributes = True


class ReadingHomeItem(BaseModel):
    library_id: int
    title: TitleResponse
    reading_language: str
    last_read_chapter: Optional[ChapterResponse] = None
    continue_chapter: Optional[ChapterResponse] = None
    last_read_at: Optional[datetime] = None
    new_chapters_count: int = 0


class NotificationItem(BaseModel):
    id: str
    kind: Literal["new_chapters", "site_update"]
    title: str
    message: str
    href: str
    created_at: datetime
    is_read: bool
    count: int = 1
    library_id: Optional[int] = None
    title_data: Optional[TitleResponse] = None
    first_chapter_number: Optional[str] = None
    latest_chapter_number: Optional[str] = None


class NotificationFeed(BaseModel):
    items: list[NotificationItem]
    unread_count: int


# --- Comment Schemas ---

class CommentCreate(BaseModel):
    title_id: Optional[int] = None
    text: str = Field(min_length=1, max_length=5000)
    parent_id: Optional[int] = None
    is_spoiler: bool = False


class CommentUpdate(BaseModel):
    text: str = Field(min_length=1, max_length=5000)
    is_spoiler: bool = False


class CommentReactionUpdate(BaseModel):
    value: int


class CommentResponse(BaseModel):
    id: int
    title_id: Optional[int]
    logical_chapter_id: Optional[int]
    user_id: int
    text: str
    parent_id: Optional[int]
    likes_count: int
    dislikes_count: int
    score: int
    my_reaction: Optional[int] = None
    is_spoiler: bool
    is_deleted: bool
    edited_at: Optional[datetime]
    created_at: datetime
    username: str
    avatar: Optional[str] = None
    avatar_frame: Optional[str] = None
    replies: list["CommentResponse"] = Field(default_factory=list)

    class Config:
        from_attributes = True


# --- Reviews ---

def _validate_inline_spoilers(value: str) -> str:
    value = value.strip()
    if not 100 <= len(value) <= 10000:
        raise ValueError("Текст отзыва должен содержать от 100 до 10000 символов")
    parts = value.split("||")
    if len(parts) % 2 == 0 or any(not parts[index].strip() for index in range(1, len(parts), 2)):
        raise ValueError("Inline-спойлеры должны быть непустыми парными маркерами ||текст||")
    return value


class ReviewCreate(BaseModel):
    heading: Optional[str] = Field(default=None, max_length=200)
    body: str = Field(min_length=100, max_length=10000)
    is_spoiler: bool = False

    @field_validator("heading")
    @classmethod
    def normalize_heading(cls, value: Optional[str]) -> Optional[str]:
        return (value.strip() or None) if value is not None else None

    @field_validator("body")
    @classmethod
    def validate_body(cls, value: str) -> str:
        return _validate_inline_spoilers(value)


class ReviewUpdate(ReviewCreate):
    pass


class ReviewResponse(BaseModel):
    id: int
    title_id: int
    user_id: Optional[int]
    username: str
    rating: int
    heading: Optional[str]
    body: str
    is_spoiler: bool
    likes_count: int
    liked_by_me: bool = False
    is_deleted: bool
    edited_at: Optional[datetime]
    created_at: datetime


# --- Translation team schemas ---

# The set the public page knows how to draw an icon for; "other" is the escape
# hatch so a team is never blocked by a service nobody listed.
TEAM_LINK_KINDS = ("boosty", "patreon", "telegram", "discord", "vk", "site", "other")


class TeamLinkPublic(BaseModel):
    kind: str
    url: str
    label: Optional[str] = None

    class Config:
        from_attributes = True


class TeamLinkInput(BaseModel):
    # No position field: the array the editor sends is the order, so a separate
    # number would be a second way to say the same thing.
    kind: str = Field(pattern="^(boosty|patreon|telegram|discord|vk|site|other)$")
    url: str = Field(min_length=1, max_length=2000, pattern=r"^https?://")
    label: Optional[str] = Field(default=None, max_length=64)


class TeamPublic(BaseModel):
    id: int
    slug: str
    name: str
    description: str = ""
    avatar_url: Optional[str] = None
    banner_url: Optional[str] = None
    is_verified: bool = False
    links: List[TeamLinkPublic] = Field(default_factory=list)
    titles_count: int = 0
    chapters_count: int = 0

    class Config:
        from_attributes = True


class TeamListResponse(BaseModel):
    total: int
    items: List[TeamPublic]


class TeamMembershipResponse(BaseModel):
    id: int
    slug: str
    name: str
    role: str


class TeamUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=1, max_length=120)
    description: Optional[str] = Field(default=None, max_length=4000)


class TeamReleaseResponse(BaseModel):
    release_id: int
    title_id: int
    title_name: str
    title_cover: Optional[str] = None

    _absolute_cover = field_validator("title_cover")(classmethod(lambda cls, value: public_cover_url(value)))
    chapter_number: str
    # Read-only here: whichever catalogue source knows the volume fills it in,
    # and the team screens show it without being able to change it.
    volume_number: Optional[str] = None
    name: Optional[str] = None
    language: str
    pages_count: int
    is_available: bool
    created_at: datetime
    updated_at: datetime


class TeamReleaseListResponse(BaseModel):
    total: int
    items: List[TeamReleaseResponse]


# --- Titles a team brings in itself ---

class ExternalTitleCandidate(BaseModel):
    """One search hit from the outside metadata catalogue."""

    source: str
    source_id: str
    name: str
    original_name: str = ""
    type: str
    year: Optional[int] = None
    cover_url: Optional[str] = None


class ExternalTitleLookupResponse(BaseModel):
    items: List[ExternalTitleCandidate]


class ExternalTitleDraft(BaseModel):
    """A filled-in form, not a title. Every field is the team's to correct."""

    source: str
    source_id: str
    title: str
    localized_titles: dict[str, str] = {}
    alt_titles: List[str] = []
    description: str = ""
    type: str
    status: str
    year: Optional[int] = None
    genres: List[str] = []
    cover_url: Optional[str] = None


class TeamTitleCreate(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    localized_titles: dict[str, str] = Field(default_factory=dict)
    alt_titles: List[str] = Field(default_factory=list, max_length=30)
    description: str = Field("", max_length=8000)
    type: str = Field("manga", pattern="^(manga|manhwa|manhua)$")
    status: str = Field("ongoing", pattern="^(ongoing|completed|hiatus|cancelled)$")
    year: Optional[int] = Field(None, ge=1900, le=2200)
    genres: List[str] = Field(default_factory=list, max_length=30)
    is_adult: bool = False
    # Where the draft came from, when it came from anywhere. Kept so a second
    # team looking up the same work is told the title already exists instead of
    # creating a duplicate nobody can merge afterwards.
    source: Optional[str] = None
    source_id: Optional[str] = None
    # Mirrored into our own storage, and only from the catalogue we asked.
    cover_url: Optional[str] = None


# The languages a name may be filed under here. The same five the chapter
# language picker offers, because a name is only worth adding in a language
# someone reads chapters in.
NAME_LANGUAGES = ("ru", "en", "ja", "ko", "zh")


class TeamTitleNames(BaseModel):
    """Names to add to a title that has none in that language.

    Additions only, and the endpoint enforces that: the row is the catalogue's,
    shared by every reader and every other team, and nothing records who wrote
    which name. The schema only has to keep the input sane.
    """

    localized_titles: dict[str, str] = Field(default_factory=dict)
    alt_titles: List[str] = Field(default_factory=list, max_length=10)

    @field_validator("localized_titles")
    @classmethod
    def _known_languages(cls, value: dict[str, str]) -> dict[str, str]:
        named = {code: name.strip() for code, name in value.items() if name.strip()}
        unknown = sorted(set(named) - set(NAME_LANGUAGES))
        if unknown:
            raise ValueError("Неизвестный язык названия: " + ", ".join(unknown))
        if any(len(name) > 300 for name in named.values()):
            raise ValueError("Название длиннее 300 символов")
        return named

    @field_validator("alt_titles")
    @classmethod
    def _trimmed(cls, value: List[str]) -> List[str]:
        named = [name.strip() for name in value if name.strip()]
        if any(len(name) > 300 for name in named):
            raise ValueError("Название длиннее 300 символов")
        return named


class TeamReleaseUpdate(BaseModel):
    name: Optional[str] = Field(default=None, max_length=200)
    chapter_number: Optional[str] = Field(default=None, min_length=1, max_length=32)
    language: Optional[str] = Field(default=None, pattern="^(ru|en|ja|ko|zh)$")
    is_available: Optional[bool] = None


class ChapterPagePublic(BaseModel):
    id: int
    position: int
    url: str
    width: int
    height: int


class PageOrderRequest(BaseModel):
    page_ids: List[int] = Field(min_length=1)


class TeamCreateRequest(BaseModel):
    slug: str = Field(min_length=2, max_length=64, pattern="^[a-z0-9][a-z0-9-]*$")
    name: str = Field(min_length=1, max_length=120)
    owner_user_id: int


class TeamMemberRequest(BaseModel):
    user_id: int
    role: str = Field(default="editor", pattern="^(owner|editor)$")


# --- Bug reports ---

# Long enough that nobody writing in good faith reaches it, short enough that a
# report still fits in one Telegram message beside its metadata. The frontend
# reads this same number from /api/feedback/config rather than keeping a copy.
BUG_REPORT_MAX_LENGTH = 3000
# What the reader picks before writing anything. The point is triage, not
# taxonomy: four buckets that map to how a report gets acted on, and "other" is
# the honest answer often enough to be the default.
BUG_REPORT_CATEGORIES = ("page", "chapter", "site", "other")


class BugReportRequest(BaseModel):
    description: str = Field(min_length=1, max_length=BUG_REPORT_MAX_LENGTH)
    category: str = Field(default="other", pattern="^(page|chapter|site|other)$")
    # Optional on purpose. Demanding a way to reply turns a ten-second report
    # into a decision about giving out an address, and most reports need no
    # reply at all.
    contact: Optional[str] = Field(default=None, max_length=200)
    page_url: Optional[str] = Field(default=None, max_length=2000)
    # What the reader was looking at, in words, filled in by the page that knows
    # -- the reader sends "Title · Chapter 12 · page 5 · Source". The URL
    # names the same chapter as two ids, which is a lookup before triage can
    # even start. Short on purpose: it is a label, not a second description.
    context: Optional[str] = Field(default=None, max_length=300)
    # Honeypot. A field no human sees, so anything in it came from a bot filling
    # every input on the page. Named for what a bot expects to find rather than
    # for what it does.
    website: Optional[str] = Field(default=None, max_length=200)

    @field_validator("description")
    @classmethod
    def require_real_text(cls, value: str) -> str:
        text = value.strip()
        if not text:
            raise ValueError("Опишите, что пошло не так")
        return text

    @field_validator("contact", "context")
    @classmethod
    def blank_is_absent(cls, value: Optional[str]) -> Optional[str]:
        return (value or "").strip() or None

    @field_validator("page_url")
    @classmethod
    def only_web_urls(cls, value: Optional[str]) -> Optional[str]:
        """Drop anything that is not an ordinary web address.

        The value is sent by the browser and lands in a message read by a
        person, so a `javascript:` or `data:` URL has no business in it. An
        unusable value is dropped rather than rejected: the address is a
        convenience for triage, and losing it must not cost the report.
        """
        url = (value or "").strip()
        if not url.startswith(("http://", "https://")):
            return None
        return url


# UserResponse names TeamMembershipResponse before it exists, so the reference is
# resolved once the whole module is defined.
UserResponse.model_rebuild()


class StreakLeader(BaseModel):
    username: str
    place: int
    days: int
    is_me: bool
    avatar: str | None = None
