import os
from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, BackgroundTasks
from fastapi.responses import FileResponse
from sqlalchemy.orm import Session
from pathlib import Path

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

from services.voice_tutor_service import (
    LevelInput,
    SCENE_AUDIO_DIR,
    VISUAL_CACHE_DIR,
    VoiceOption,
    get_or_create_storyboard_playlist,
    get_or_create_voice_lesson,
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
    

@router.get("/pdfs/{syllabus_id}/tutor/voice")
async def get_ai_voice_tutor_audio(
    syllabus_id: int,
    chapter_name: str,
    level: LevelInput = "medium",
    topic: Optional[str] = None,
    voice: VoiceOption = "female",
    force_regenerate: bool = False,
    db: Session = Depends(get_db),
):
    """Returns playable MP3 audio of the Indian/Kerala AI teacher locked to DB material."""
    try:
        result = await get_or_create_voice_lesson(
            syllabus_id=syllabus_id,
            chapter_name=chapter_name,
            level=level,
            db=db,
            topic=topic,
            voice=voice,
            force_regenerate=force_regenerate,
        )
        return FileResponse(
            path=result["audio_path"],
            media_type="audio/mpeg",
            filename=f"tutor_{syllabus_id}_{result['difficulty']}.mp3",
        )
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Voice generation failed: {e}")


@router.get("/pdfs/{syllabus_id}/tutor/voice-script")
async def get_ai_voice_tutor_script(
    syllabus_id: int,
    chapter_name: str,
    level: LevelInput = "medium",
    topic: Optional[str] = None,
    voice: VoiceOption = "female",
    force_regenerate: bool = False,
    db: Session = Depends(get_db),
):
    """Returns the exact spoken teacher script + audio URL for synced frontend display."""
    try:
        result = await get_or_create_voice_lesson(
            syllabus_id=syllabus_id,
            chapter_name=chapter_name,
            level=level,
            db=db,
            topic=topic,
            voice=voice,
            force_regenerate=force_regenerate,
        )
        return {
            "syllabus_id": syllabus_id,
            "chapter_name": chapter_name,
            "topic": result["topic"],
            "difficulty": result["difficulty"],
            "voice": result["voice"],
            "cached": result["cached"],
            "script": result["script"],
            "audio_url": (
                f"/pdfs/{syllabus_id}/tutor/voice"
                f"?chapter_name={chapter_name}&level={level}&voice={voice}"
            ),
        }
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Voice script generation failed: {e}")


@router.get("/pdfs/{syllabus_id}/tutor/storyboard-playlist")
async def get_storyboard_voice_playlist(
    syllabus_id: int,
    chapter_name: str,
    level: LevelInput = "medium",
    topic: Optional[str] = None,
    voice: VoiceOption = "female",
    force_regenerate: bool = False,
    db: Session = Depends(get_db),
):
    """Returns the 5-stage Visual + Voice playlist with cached per-scene MP3 URLs."""
    try:
        return await get_or_create_storyboard_playlist(
            syllabus_id=syllabus_id,
            chapter_name=chapter_name,
            level=level,
            db=db,
            topic=topic,
            voice=voice,
            force_regenerate=force_regenerate,
        )
    except LookupError as e:
        raise HTTPException(status_code=404, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=500, detail=f"Storyboard audio generation failed: {e}")


@router.get("/pdfs/audio/scenes/{filename}")
def stream_scene_audio(filename: str):
    """Streams a cached scene MP3 directly from local storage (zero AI calls)."""
    safe_name = Path(filename).name
    audio_path = SCENE_AUDIO_DIR / safe_name
    if not audio_path.exists():
        raise HTTPException(status_code=404, detail="Scene audio file not found.")
    return FileResponse(path=str(audio_path), media_type="audio/mpeg", filename=safe_name)


@router.get("/pdfs/visuals/{filename}")
def stream_scene_visual(filename: str):
    """Streams a cached textbook diagram PNG directly from local storage."""
    safe_name = Path(filename).name
    img_path = VISUAL_CACHE_DIR / safe_name
    if not img_path.exists():
        raise HTTPException(status_code=404, detail="Visual file not found.")
    return FileResponse(path=str(img_path), media_type="image/png", filename=safe_name)