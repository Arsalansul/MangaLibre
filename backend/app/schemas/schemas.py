from pydantic import BaseModel, EmailStr
from typing import Optional, List
from datetime import datetime


# --- Title Schemas ---

class GenreBase(BaseModel):
    name: str
    slug: str


class GenreResponse(GenreBase):
    id: int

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
    description: Optional[str] = None
    cover_image: Optional[str] = None
    status: Optional[str] = None
    type: Optional[str] = None
    rating: Optional[float] = 0.0
    year: Optional[int] = None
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


class TitleResponse(BaseModel):
    id: int
    mangadex_id: str
    title: str
    localized_titles: dict[str, str] = {}
    alt_titles: List[str]
    description: Optional[str]
    cover_image: Optional[str]
    status: Optional[str]
    type: Optional[str]
    rating: float
    rating_count: int
    year: Optional[int]
    is_adult: bool
    genres: List[GenreResponse] = []
    authors: List[AuthorResponse] = []

    class Config:
        from_attributes = True


class TitleListResponse(BaseModel):
    total: int
    items: List[TitleResponse]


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

    class Config:
        from_attributes = True


# --- User Schemas ---

class UserBase(BaseModel):
    username: str
    email: EmailStr


class UserCreate(UserBase):
    password: str


class UserUpdate(BaseModel):
    username: Optional[str] = None
    email: Optional[EmailStr] = None
    avatar: Optional[str] = None


class UserResponse(UserBase):
    id: int
    avatar: Optional[str]
    rating: int
    is_active: bool

    class Config:
        from_attributes = True


class Token(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"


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


class LibraryResponse(BaseModel):
    id: int
    title_id: int
    status: str
    score: Optional[int]
    notes: Optional[str]
    title: TitleResponse

    class Config:
        from_attributes = True


# --- Comment Schemas ---

class CommentCreate(BaseModel):
    title_id: int
    text: str
    parent_id: Optional[int] = None


class CommentResponse(BaseModel):
    id: int
    title_id: int
    user_id: int
    text: str
    parent_id: Optional[int]
    likes_count: int
    created_at: datetime
    username: str

    class Config:
        from_attributes = True
