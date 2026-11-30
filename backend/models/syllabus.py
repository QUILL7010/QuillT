from sqlalchemy import Column, DateTime, Integer, String, Text
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.sql import func

from db import Base


class Syllabus(Base):
    __tablename__ = "pdf_documents"

    id = Column(Integer, primary_key=True, index=True)
    filename = Column(String(255), nullable=False)
    file_path = Column(String(500), nullable=False)
    file_size_bytes = Column(Integer, nullable=False, default=0)
    page_count = Column(Integer, nullable=False)

    # Auto-parsed metadata (e.g., CBSE-06-MATHS-2026.pdf)
    board = Column(String(50), nullable=True, index=True)
    grade = Column(String(20), nullable=True, index=True)
    subject = Column(String(100), nullable=True, index=True)
    academic_year = Column(String(20), nullable=True)

    # Ingestion status
    status = Column(String(30), nullable=False, default="completed")
    error_message = Column(Text, nullable=True)

    # Raw & Structured Content
    extracted_text = Column(Text, nullable=True)
    structured_data = Column(JSONB, nullable=True)  # Option A: Syllabus Tree
    question_bank = Column(JSONB, nullable=True)    # Option B: Question Bank

    uploaded_at = Column(DateTime(timezone=True), server_default=func.now())