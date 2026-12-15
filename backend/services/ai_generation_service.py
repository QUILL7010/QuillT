import os
import time
from typing import Optional

from numpy import record
import pymupdf
from google import genai
from google.genai import types
from sqlalchemy.orm import Session

from db.postgres_db import SessionLocal
from models.study_material import ChapterStudyMaterial
from models.syllabus import Syllabus
from schemas.study_material import (
    ChapterListOutput,
    DifficultyLevel,
    GeminiChapterCurriculumOutput,
    GenerateMaterialRequest,
    TutorMaterialResponse,
)

GEMINI_MODELS = [
    "gemini-3.5-flash-lite",
    "gemini-2.5-flash",
    "gemini-2.5-flash-lite",
]


def _generate_with_retry(
    client: genai.Client,
    contents: list,
    config: types.GenerateContentConfig,
    max_retries_per_model: int = 2,
):
    """Retries on 503/429 and falls back to the next Gemini model if high demand persists."""
    last_error = None

    for model_name in GEMINI_MODELS:
        for attempt in range(1, max_retries_per_model + 1):
            try:
                return client.models.generate_content(
                    model=model_name,
                    contents=contents,
                    config=config,
                )
            except Exception as e:
                last_error = e
                err_text = str(e)
                is_transient = (
                    "503" in err_text
                    or "429" in err_text
                    or "UNAVAILABLE" in err_text
                    or "NOT_FOUND" in err_text
                )
                if is_transient:
                    if attempt < max_retries_per_model:
                        wait_sec = 2 * attempt
                        print(
                            f"[AI] {model_name} busy (attempt {attempt}/{max_retries_per_model}). Retrying in {wait_sec}s...",
                            flush=True,
                        )
                        time.sleep(wait_sec)
                        continue
                    print(
                        f"[AI] {model_name} unavailable. Falling back to next model...",
                        flush=True,
                    )
                    break
                raise

    raise last_error


def _get_chapter_pages(syllabus: Syllabus, chapter_name: str) -> list[int]:
    target = chapter_name.strip().lower()

    for ch in (syllabus.structured_data or {}).get("chapters", []):
        name = (ch.get("chapter_name") or ch.get("chapter") or "").strip().lower()
        if name == target and ch.get("start_page") and ch.get("end_page"):
            with pymupdf.open(syllabus.file_path) as doc:
                total = len(doc)
            start = max(1, min(int(ch["start_page"]), total))
            end = max(start, min(int(ch["end_page"]), total))
            return list(range(start, end + 1))

    pages = sorted(
        {
            item["page_number"]
            for item in (syllabus.question_bank or [])
            if item.get("chapter", "").strip().lower() == target
            and item.get("page_number") is not None
        }
    )
    if pages:
        return pages

    with pymupdf.open(syllabus.file_path) as doc:
        return list(range(1, len(doc) + 1))


def _slice_pdf_pages(file_path: str, page_numbers: list[int]) -> bytes:
    with pymupdf.open(file_path) as src_doc:
        sliced_doc = pymupdf.open()
        for page_num in page_numbers:
            if 1 <= page_num <= len(src_doc):
                sliced_doc.insert_pdf(src_doc, from_page=page_num - 1, to_page=page_num - 1)
        pdf_bytes = sliced_doc.tobytes()
        sliced_doc.close()
    return pdf_bytes


def _detect_chapters_with_gemini(file_path: str) -> list[dict]:
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not configured.")

    with open(file_path, "rb") as f:
        pdf_bytes = f.read()

    client = genai.Client(api_key=api_key)
    prompt = (
        "Analyze this textbook/syllabus PDF and list all chapters or main units "
        "in order with their exact 1-indexed start_page and end_page numbers."
    )

    response = _generate_with_retry(
        client=client,
        contents=[
            types.Part.from_bytes(data=pdf_bytes, mime_type="application/pdf"),
            prompt,
        ],
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=ChapterListOutput,
            temperature=0.0,
        ),
    )

    parsed = ChapterListOutput.model_validate_json(response.text)
    return [ch.model_dump() for ch in parsed.chapters]


def generate_chapter_materials(
    syllabus_id: int,
    req: GenerateMaterialRequest,
    db: Session,
) -> ChapterStudyMaterial:
    syllabus = db.query(Syllabus).filter(Syllabus.id == syllabus_id).first()
    if not syllabus:
        raise LookupError("Syllabus not found.")
    if not os.path.exists(syllabus.file_path):
        raise FileNotFoundError("PDF file missing from disk.")

    existing = (
        db.query(ChapterStudyMaterial)
        .filter(
            ChapterStudyMaterial.syllabus_id == syllabus_id,
            ChapterStudyMaterial.chapter_name.ilike(req.chapter_name.strip()),
        )
        .first()
    )
    if existing and not req.force_regenerate:
        return existing

    page_numbers = _get_chapter_pages(syllabus, req.chapter_name)
    chapter_pdf_bytes = _slice_pdf_pages(syllabus.file_path, page_numbers)
    page_range = f"{page_numbers[0]}-{page_numbers[-1]}"
    subject_name = syllabus.subject or "General"

    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not configured in environment.")

    client = genai.Client(api_key=api_key)
    prompt = (
        f"You are an experienced, patient school teacher creating permanent, curriculum-locked "
        f"AI Tutor lessons for Subject '{subject_name}', Board '{syllabus.board or 'School'}', "
        f"Grade '{syllabus.grade or ''}', Chapter '{req.chapter_name}' using ONLY the attached PDF pages.\n\n"
        f"Follow this exact classroom teaching flow:\n"
        f"1. chapter_introduction: Write a warm, engaging 3-4 sentence teacher introduction to the syllabus "
        f"and this chapter—explain what the student is about to learn and why it matters.\n"
        f"2. Extract the main topics in this chapter. For EACH topic, provide:\n"
        f"   - subject ('{subject_name}'), chapter ('{req.chapter_name}'), topic name, and clear learning_objectives.\n"
        f"   - Three ability tracks under by_difficulty: 'easy', 'medium', and 'hard'.\n"
        f"3. Inside EACH ability track ('easy', 'medium', 'hard'), write rich, student-friendly content:\n"
        f"   - topic_introduction: 2-3 sentences introducing the topic like a teacher starting class.\n"
        f"   - study_material: A thorough, multi-paragraph explanation (at least 150-250 words) teaching the concept "
        f"step by step, calibrated to that difficulty level (simple intuitive language for 'easy', "
        f"standard textbook depth for 'medium', deeper reasoning/proofs for 'hard').\n"
        f"   - key_points: 3-5 crisp rules, formulas, or takeaways to remember.\n"
        f"   - worked_problems: {req.num_worked_problems_per_level} complete step-by-step solved problems "
        f"(using actual numbers, angles, or proofs from the PDF) with problem_statement, given, numbered steps, and final_answer.\n"
        f"   - questions: {req.num_questions_per_level} conceptual Q&A items.\n"
        f"   - examples: {req.num_examples_per_level} relatable real-world examples with explanations.\n"
        f"   - quiz: {req.num_quiz_per_level} multiple-choice questions (4 options each) with correct_answer and explanation.\n\n"
        f"   - storyboard_scenes: Exactly 5 synchronized visual-and-voice scenes following global student psychology "
        f"(Dual Coding, Micro-Chunking, Progressive Reveal, Active Recall) in an Indian/Kerala classroom teacher voice:\n"
        f"       1) stage='hook' (visual_type='real_world_card'): 20-30s warm greeting + relatable real-world hook.\n"
        f"       2) stage='visual_concept' (visual_type='pdf_diagram'): 60-90s core concept explanation. "
        f"Put only 3-5 short keywords in on_screen_keywords (NO walls of text) and reference the PDF figure in diagram_hint.\n"
        f"       3) stage='guided_problem' (visual_type='blackboard_steps'): 60-90s step-by-step walkthrough of one worked problem. "
        f"Put each step as a separate string in blackboard_steps for progressive reveal.\n"
        f"       4) stage='micro_check' (visual_type='micro_check_card'): 15-20s quick active-recall pause. "
        f"Populate micro_check with 1 quick question, 4 options, correct_answer, and short spoken correct/incorrect feedback.\n"
        f"       5) stage='anchor_recap' (visual_type='summary_card'): 20-30s encouraging summary with 3 crisp rules in on_screen_keywords.\n"
        f"     CRITICAL for voice_script: Plain spoken text ONLY (no Markdown, bullets, or LaTeX; write symbols as words like 'angle A B C', '60 degrees', 'equals'). "
        f"Calibrate tone: warm and reassuring for 'easy', structured for 'medium', analytical with 'why' prompts for 'hard'.\n\n"
        f"Stay strictly grounded in the attached PDF pages."
    )

    response = _generate_with_retry(
        client=client,
        contents=[
            types.Part.from_bytes(data=chapter_pdf_bytes, mime_type="application/pdf"),
            prompt,
        ],
        config=types.GenerateContentConfig(
            response_mime_type="application/json",
            response_schema=GeminiChapterCurriculumOutput,
            temperature=0.0,
        ),
    )

    parsed = GeminiChapterCurriculumOutput.model_validate_json(response.text)
    topics_dumped = [t.model_dump() for t in parsed.topics]

    # Flatten unique chapter-level learning objectives in order
    chapter_objectives: list[str] = []
    for t in parsed.topics:
        for obj in t.learning_objectives:
            if obj not in chapter_objectives:
                chapter_objectives.append(obj)

    if existing:
        existing.subject = parsed.subject or subject_name
        existing.chapter_introduction = parsed.chapter_introduction
        existing.page_range = page_range
        existing.learning_objectives = chapter_objectives
        existing.topics = topics_dumped
        db.commit()
        db.refresh(existing)
        return existing

    record = ChapterStudyMaterial(
        syllabus_id=syllabus_id,
        subject=parsed.subject or subject_name,
        chapter_name=req.chapter_name.strip(),
        chapter_introduction=parsed.chapter_introduction,
        page_range=page_range,
        learning_objectives=chapter_objectives,
        topics=topics_dumped,
    )
    db.add(record)
    db.commit()
    db.refresh(record)
    return record


def get_tutor_material(
    syllabus_id: int,
    chapter_name: str,
    difficulty: DifficultyLevel,
    db: Session,
    topic: Optional[str] = None,
) -> TutorMaterialResponse:
    """Strictly reads pre-mapped, deterministic material from PostgreSQL for AI Tutor."""
    record = (
        db.query(ChapterStudyMaterial)
        .filter(
            ChapterStudyMaterial.syllabus_id == syllabus_id,
            ChapterStudyMaterial.chapter_name.ilike(chapter_name.strip()),
        )
        .first()
    )
    if not record or not record.topics:
        raise LookupError("Mapped study material not found for this chapter.")

    selected_topic = None
    if topic:
        target_topic = topic.strip().lower()
        for t in record.topics:
            if t.get("topic", "").strip().lower() == target_topic:
                selected_topic = t
                break
        if not selected_topic:
            raise LookupError(f"Topic '{topic}' not found in chapter '{chapter_name}'.")
    else:
        selected_topic = record.topics[0]

    by_diff = selected_topic.get("by_difficulty") or {}
    pack = by_diff.get(difficulty)
    if not pack:
        raise LookupError(f"Difficulty '{difficulty}' not mapped for topic '{selected_topic.get('topic')}'.")

    return TutorMaterialResponse(
        syllabus_id=record.syllabus_id,
        subject=record.subject,
        chapter=record.chapter_name,
        chapter_introduction=record.chapter_introduction or "",
        topic=selected_topic.get("topic", ""),
        difficulty=difficulty,
        learning_objectives=selected_topic.get("learning_objectives") or record.learning_objectives or [],
        topic_introduction=pack.get("topic_introduction", ""),
        study_material=pack.get("study_material", ""),
        key_points=pack.get("key_points", []),
        worked_problems=pack.get("worked_problems", []),
        questions=pack.get("questions", []),
        examples=pack.get("examples", []),
        quiz=pack.get("quiz", []),
        storyboard_scenes=pack.get("storyboard_scenes", []),
    )


def generate_all_chapters_background(
    syllabus_id: int,
    num_questions_per_level: int = 3,
    num_examples_per_level: int = 2,
    num_quiz_per_level: int = 3,
) -> None:
    db = SessionLocal()
    try:
        syllabus = db.query(Syllabus).filter(Syllabus.id == syllabus_id).first()
        if not syllabus or not os.path.exists(syllabus.file_path):
            return

        structured = dict(syllabus.structured_data or {})
        chapters = structured.get("chapters", [])

        if not chapters:
            print(f"[AI] Detecting chapters for syllabus {syllabus_id}...", flush=True)
            chapters = _detect_chapters_with_gemini(syllabus.file_path)
            structured["chapters"] = chapters
            structured["total_chapters"] = len(chapters)
            syllabus.structured_data = structured
            db.commit()
            print(f"[AI] Detected {len(chapters)} chapters.", flush=True)

        for chapter in chapters:
            chapter_name = (
                chapter.get("chapter_name")
                or chapter.get("chapter")
                or chapter.get("name")
            )
            if not chapter_name:
                continue

            req = GenerateMaterialRequest(
                chapter_name=chapter_name,
                num_questions_per_level=num_questions_per_level,
                num_examples_per_level=num_examples_per_level,
                num_quiz_per_level=num_quiz_per_level,
                force_regenerate=False,
            )
            try:
                print(f"[AI] Generating materials for '{chapter_name}'...", flush=True)
                generate_chapter_materials(syllabus_id, req, db)
                print(f"[AI] Done: '{chapter_name}'", flush=True)
                time.sleep(2)
            except Exception as e:
                print(f"[AI] Failed for '{chapter_name}': {e}", flush=True)
    finally:
        db.close()


def get_materials_for_syllabus(
    syllabus_id: int, db: Session, chapter_name: Optional[str] = None
) -> list[ChapterStudyMaterial]:
    query = db.query(ChapterStudyMaterial).filter(
        ChapterStudyMaterial.syllabus_id == syllabus_id
    )
    if chapter_name:
        query = query.filter(ChapterStudyMaterial.chapter_name.ilike(chapter_name.strip()))
    return query.order_by(ChapterStudyMaterial.id.asc()).all()