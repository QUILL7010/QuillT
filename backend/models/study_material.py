from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.sql import func
from sqlalchemy import Column, DateTime, ForeignKey, Integer, String, Text, UniqueConstraint

from db.postgres_db import Base


class ChapterStudyMaterial(Base):
    __tablename__ = "chapter_study_materials"
    __table_args__ = (
        UniqueConstraint("syllabus_id", "chapter_name", name="uq_syllabus_chapter"),
    )

    id = Column(Integer, primary_key=True, index=True)
    syllabus_id = Column(
        Integer, ForeignKey("pdf_documents.id", ondelete="CASCADE"), nullable=False, index=True
    )
    subject = Column(String(120), nullable=False, index=True)
    chapter_name = Column(String(255), nullable=False, index=True)
    page_range = Column(String(50), nullable=True)
    
    chapter_introduction = Column(Text, nullable=True)

    learning_objectives = Column(JSONB, nullable=False, default=list)
    topics = Column(JSONB, nullable=False, default=list)

    created_at = Column(DateTime(timezone=True), server_default=func.now())