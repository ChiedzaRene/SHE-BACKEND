from datetime import datetime
from typing import List, Optional
import html
import bleach
from pydantic import BaseModel, Field, field_validator


def sanitize_text(value: Optional[str]) -> Optional[str]:
    """Strips all HTML/script tags from user-provided string inputs."""
    if isinstance(value, str):
        return html.unescape(bleach.clean(value, tags=[], strip=True)).strip()
    return value


class TrainingCreate(BaseModel):
    site_id: int = Field(..., gt=0, description="Site ID must be a positive integer")
    training_module: str = Field(..., min_length=2, max_length=200)
    personnel: str = Field(..., min_length=2, max_length=255)
    trainer_name: Optional[str] = Field(default=None, max_length=150)
    trainer_position: Optional[str] = Field(default=None, max_length=150)
    trained_employees: Optional[int] = Field(default=0, ge=0)
    total_employees: Optional[int] = Field(default=0, ge=0)
    type: Optional[str] = Field(default=None, max_length=100)
    comments: Optional[str] = Field(default=None, max_length=2000)

    @field_validator(
        "training_module",
        "personnel",
        "trainer_name",
        "trainer_position",
        "type",
        "comments",
        mode="before",
    )
    @classmethod
    def clean_text_inputs(cls, value: Optional[str]) -> Optional[str]:
        return sanitize_text(value)


class TrainingUpdate(BaseModel):
    training_module: Optional[str] = Field(default=None, min_length=2, max_length=200)
    personnel: Optional[str] = Field(default=None, min_length=2, max_length=255)
    trainer_name: Optional[str] = Field(default=None, max_length=150)
    trainer_position: Optional[str] = Field(default=None, max_length=150)
    trained_employees: Optional[int] = Field(default=None, ge=0)
    total_employees: Optional[int] = Field(default=None, ge=0)
    type: Optional[str] = Field(default=None, max_length=100)
    comments: Optional[str] = Field(default=None, max_length=2000)

    @field_validator(
        "training_module",
        "personnel",
        "trainer_name",
        "trainer_position",
        "type",
        "comments",
        mode="before",
    )
    @classmethod
    def clean_text_inputs(cls, value: Optional[str]) -> Optional[str]:
        return sanitize_text(value)


class TrainingResponse(BaseModel):
    id: int
    site_id: int
    user_id: int
    training_module: str
    personnel: str
    trainer_name: Optional[str] = None
    trainer_position: Optional[str] = None
    trained_employees: int
    total_employees: int
    date: Optional[datetime] = None
    type: Optional[str] = None
    comments: Optional[str] = None
    document_name: Optional[str] = None
    document_type: Optional[str] = None
    document_size: Optional[int] = None
    session_id: Optional[str] = None
    session_sites: List[int] = []   # every site given this training in the same session
    has_document: bool = False
    document_viewable: bool = False
    video_link: Optional[str] = None
    status: str = "verified"            # submitted (by the site), verified, or returned (sent back to the site)
    verified_at: Optional[datetime] = None
    review_note: Optional[str] = None
    recorded_by_name: Optional[str] = None
    recorded_by_site: bool = False      # recorded by the site's own manager rather than the SHE team
    verified_by_name: Optional[str] = None

    class Config:
        from_attributes = True