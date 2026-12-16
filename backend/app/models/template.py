from datetime import datetime
from typing import Optional

from bson import ObjectId
from pydantic import BaseModel, Field, model_validator


class TemplateCreate(BaseModel):
    name: str = Field(..., min_length=2, max_length=200)
    description: Optional[str] = None
    content: Optional[str] = None
    service_id: Optional[str] = None
    is_active: bool = True


class TemplateUpdate(BaseModel):
    name: Optional[str] = Field(default=None, min_length=2, max_length=200)
    description: Optional[str] = None
    content: Optional[str] = None
    service_id: Optional[str] = None
    is_active: Optional[bool] = None


class TemplateResponse(BaseModel):
    id: str = Field(alias="_id")
    company_id: Optional[str] = None
    name: str
    description: Optional[str] = None
    content: Optional[str] = None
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
