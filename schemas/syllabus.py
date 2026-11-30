from datetime import datetime
from typing import Any, Optional

from pydantic import BaseModel, ConfigDict


class SyllabusListItem(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    filename: str
    board: Optional[str] = None
    grade: Optional[str] = None
    subject: Optional[str] = None
    academic_year: Optional[str] = None
    page_count: int
    file_size_bytes: int
    status: str
    uploaded_at: Optional[datetime] = None


class SyllabusDetailResponse(SyllabusListItem):
    file_path: str
    structured_data: Optional[dict[str, Any]] = None
    question_bank: Optional[list[dict[str, Any]]] = None


class SyllabusUploadResponse(SyllabusListItem):
    chapters_extracted: int
    questions_extracted: int
    structured_data: Optional[dict[str, Any]] = None