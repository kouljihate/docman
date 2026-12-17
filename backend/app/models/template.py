from datetime import datetime
from typing import Literal, Optional

from bson import ObjectId
from pydantic import BaseModel, Field, model_validator

from app.utils.template_render import validate_template_html

# Supported dual-language pairs for a document template.
PAIR_LANGS = {
    "ar-fr": ("ar", "fr"),
    "ar-en": ("ar", "en"),
}
LanguagePair = Literal["ar-fr", "ar-en"]


def normalize_i18n(value, pair, field):
    """Validate a two-language map for `pair` and return the cleaned map.

    A dual-language field must hold non-empty text in both languages of the
    pair (Arabic and French, or Arabic and English). Other languages are
    rejected. Returns None for an empty value.
    """
    if value is None:
        return None
    if not isinstance(value, dict):
        raise ValueError(f"{field} must be an object keyed by language")
    languages = PAIR_LANGS.get(pair) or PAIR_LANGS["ar-fr"]
    cleaned = {}
    for lang, text in value.items():
        if lang not in languages:
            raise ValueError(
                f"{field}: language '{lang}' is not part of the {pair} pair"
            )
        text = (text or "").strip() if isinstance(text, str) else ""
        if text:
            cleaned[lang] = text
    missing = [lang for lang in languages if lang not in cleaned]
    if missing:
        raise ValueError(
            f"{field} needs both languages of {pair}: missing {', '.join(missing)}"
        )
    return cleaned


class TemplateCreate(BaseModel):
    # Single-language base fields stay accepted for older clients.
    name: Optional[str] = Field(default=None, min_length=2, max_length=200)
    description: Optional[str] = None
    content: Optional[str] = None
    # Dual-language fields: Arabic/French or Arabic/English.
    language_pair: LanguagePair = "ar-fr"
    name_i18n: Optional[dict[str, str]] = None
    description_i18n: Optional[dict[str, str]] = None
    content_i18n: Optional[dict[str, str]] = None
    service_id: Optional[str] = None
    is_active: bool = True

    @model_validator(mode="after")
    def validate_languages(self):
        if not self.name and not self.name_i18n:
            raise ValueError("name or name_i18n is required")
        if self.name_i18n:
            self.name_i18n = normalize_i18n(self.name_i18n, self.language_pair, "name_i18n")
            self.name = self.name_i18n["ar"]
        if self.description_i18n:
            self.description_i18n = normalize_i18n(
                self.description_i18n, self.language_pair, "description_i18n"
            )
        if self.content_i18n:
            self.content_i18n = normalize_i18n(
                self.content_i18n, self.language_pair, "content_i18n"
            )
        # Content is HTML rendered with Jinja2: reject broken template syntax.
        if self.content:
            validate_template_html(self.content)
        for lang, text in (self.content_i18n or {}).items():
            try:
                validate_template_html(text)
            except ValueError as exc:
                raise ValueError(f"content_i18n.{lang}: {exc}") from exc
        return self


class TemplateUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=2, max_length=200)
    description: Optional[str] = None
    content: Optional[str] = None
    language_pair: Optional[LanguagePair] = None
    name_i18n: Optional[dict[str, str]] = None
    description_i18n: Optional[dict[str, str]] = None
    content_i18n: Optional[dict[str, str]] = None
    service_id: Optional[str] = None
    is_active: Optional[bool] = None


class TemplateResponse(BaseModel):
    id: str = Field(alias="_id")
    company_id: Optional[str] = None
    name: str
    description: Optional[str] = None
    content: Optional[str] = None
    language_pair: str = "ar-fr"
    name_i18n: Optional[dict[str, str]] = None
    description_i18n: Optional[dict[str, str]] = None
    content_i18n: Optional[dict[str, str]] = None
    service_id: Optional[str] = None
    is_active: bool = True
    created_by: Optional[str] = None
    created_at: datetime
    updated_at: datetime

    @model_validator(mode="before")
    @classmethod
    def convert_object_id(cls, data):
        if isinstance(data, dict):
            for key in ("_id", "company_id", "service_id", "created_by"):
                if key in data and isinstance(data[key], ObjectId):
                    data[key] = str(data[key])
        return data
