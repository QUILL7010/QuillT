import os
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, BackgroundTasks
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session

from db.postgres_db import get_db
from schemas.study_material import (
    GenerateMaterialRequest,
    StudyMaterialResponse,
    DifficultyLevel,
    TutorMaterialResponse
    )
from schemas.syllabus import (
    SyllabusDetailResponse,
    SyllabusListItem,
    SyllabusUploadResponse,
)
from services.ai_generation_service import (
    generate_all_chapters_background,
    generate_chapter_materials,
    get_materials_for_syllabus,
    get_tutor_material,
)

from services.syllabus_ingestion_service import (
    get_all_syllabi,
    get_syllabus_by_id,
    process_and_save_syllabus,
)

router = APIRouter(tags=["Syllabus"])


@router.post("/upload-pdf", response_model=SyllabusUploadResponse)
def upload_pdf(
    background_tasks: BackgroundTasks,
    file: UploadFile = File(...),
    board: Optional[str] = Form(None),
    grade: Optional[str] = Form(None),
    subject: Optional[str] = Form(None),
    academic_year: Optional[str] = Form(None),
    db: Session = Depends(get_db),
):
    if file.content_type != "application/pdf":
        raise HTTPException(status_code=400, detail="Only PDF files are allowed.")

    manual_metadata = {
        "board": board,
        "grade": grade,
        "subject": subject,
        "academic_year": academic_year,
    }

    try:
        pdf_record = process_and_save_syllabus(file, db, manual_metadata)
    except FileExistsError as e:
        raise HTTPException(status_code=409, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=422, detail=str(e))
    except RuntimeError as e:
        raise HTTPException(status_code=500, detail=str(e))

    background_tasks.add_task(generate_all_chapters_background, pdf_record.id)
    
    structured = pdf_record.structured_data or {}
    return SyllabusUploadResponse(
        id=pdf_record.id,
        filename=pdf_record.filename,
        board=pdf_record.board,
        grade=pdf_record.grade,
        subject=pdf_record.subject,
        academic_year=pdf_record.academic_year,
        page_count=pdf_record.page_count,
        file_size_bytes=pdf_record.file_size_bytes,
        status=pdf_record.status,
        uploaded_at=pdf_record.uploaded_at,
        chapters_extracted=structured.get("total_chapters", 0),
        questions_extracted=structured.get("total_questions", 0),
        structured_data=structured,
    )


@router.get("/pdfs", response_model=list[SyllabusListItem])
def list_pdfs(db: Session = Depends(get_db)):
    return get_all_syllabi(db)


@router.get("/pdfs/{syllabus_id}", response_model=SyllabusDetailResponse)
def get_pdf_details(syllabus_id: int, db: Session = Depends(get_db)):
    record = get_syllabus_by_id(db, syllabus_id)
    if not record:
        raise HTTPException(status_code=404, detail="Syllabus not found.")
    return record


@router.get("/pdfs/{syllabus_id}/file")
def load_pdf_file(syllabus_id: int, db: Session = Depends(get_db)):
    record = get_syllabus_by_id(db, syllabus_id)
    if not record:
        raise HTTPException(status_code=404, detail="Syllabus not found.")
    if not os.path.exists(record.file_path):
        raise HTTPException(status_code=404, detail="PDF file missing from disk.")

    return FileResponse(
        path=record.file_path,
        media_type="application/pdf",
        filename=record.filename,
        headers={"Content-Disposition": f'inline; filename="{record.filename}"'},
    )


@router.post("/pdfs/{syllabus_id}/generate", response_model=StudyMaterialResponse)
def generate_study_materials(
    syllabus_id: int,
    req: GenerateMaterialRequest,
    db: Session = Depends(get_db),
):
    try:
        return generate_chapter_materials(syllabus_id, req, db)
    except (LookupError, FileNotFoundError) as e:
        raise HTTPException(status_code=404, detail=str(e))
    except ValueError as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"AI generation failed: {str(e)}")


@router.get("/pdfs/{syllabus_id}/materials", response_model=list[StudyMaterialResponse])
def list_study_materials(
    syllabus_id: int,
    chapter_name: Optional[str] = None,
    db: Session = Depends(get_db),
):
    return get_materials_for_syllabus(syllabus_id, db, chapter_name)


@router.get("/pdfs/{syllabus_id}/tutor", response_model=TutorMaterialResponse)
def get_ai_tutor_content(
    syllabus_id: int,
    chapter_name: str,
    difficulty: DifficultyLevel = "medium",
    topic: Optional[str] = None,
    db: Session = Depends(get_db),
):
    try:
        return get_tutor_material(
            syllabus_id=syllabus_id,
            chapter_name=chapter_name,
            difficulty=difficulty,
            db=db,
            topic=topic,
        )
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))