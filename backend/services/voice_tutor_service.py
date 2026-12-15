import hashlib
import json
import os
from pathlib import Path
from typing import Literal, Optional
import re
import fitz  # PyMuPDF

import edge_tts
from google import genai
from google.genai import types
from sqlalchemy.orm import Session
from models.syllabus import Syllabus

from services.ai_generation_service import _generate_with_retry, get_tutor_material

AUDIO_CACHE_DIR = Path("uploads/audio")
AUDIO_CACHE_DIR.mkdir(parents=True, exist_ok=True)

VISUAL_CACHE_DIR = Path("uploads/visuals")
VISUAL_CACHE_DIR.mkdir(parents=True, exist_ok=True)

SCENE_AUDIO_DIR = AUDIO_CACHE_DIR / "scenes"
SCENE_AUDIO_DIR.mkdir(parents=True, exist_ok=True)

VoiceOption = Literal["female", "male"]
LevelInput = Literal["low", "easy", "medium", "hard"]

INDIAN_TEACHER_VOICES = {
    "female": "en-IN-NeerjaNeural",   # Warm, clear Indian English female teacher
    "male": "en-IN-PrabhatNeural",    # Calm, clear Indian English male teacher
}

# Speaking speed tuned to student ability level
VOICE_RATE_BY_LEVEL = {
    "easy": "-10%",   # Slower, reassuring pace for low/easy learners
    "medium": "+0%",  # Natural classroom pace
    "hard": "+5%",    # Crisp, focused pace for advanced learners
}

TEACHER_PSYCHOLOGY_BY_LEVEL = {
    "easy": (
        "Student level: LOW / EASY. Use warm, reassuring, patient Indian/Kerala classroom psychology. "
        "Start by making the student feel comfortable ('Don't worry if this looks new, we will take it one small step at a time'). "
        "Break every concept into tiny, easy-to-digest sentences, pause to check understanding ('Are you with me so far?'), "
        "walk through worked problems slowly, and encourage the student before the quiz."
    ),
    "medium": (
        "Student level: MEDIUM. Use a structured, encouraging Indian/Kerala school teacher style. "
        "Connect the learning objectives clearly to the main concept, explain the key rules, "
        "walk through the worked problems logically, and highlight common mistakes to avoid."
    ),
    "hard": (
        "Student level: HARD. Use an analytical, thought-provoking Indian/Kerala teacher style. "
        "Challenge the student with 'why' questions, emphasize deeper reasoning and proofs from the material, "
        "guide them through the worked problems sharply, and push them to verify their logic."
    ),
}


def _normalize_level(level: LevelInput) -> Literal["easy", "medium", "hard"]:
    return "easy" if level == "low" else level


def _cache_key(syllabus_id: int, chapter_name: str, topic: str, difficulty: str, voice: str) -> str:
    raw = f"{syllabus_id}|{chapter_name.strip().lower()}|{topic.strip().lower()}|{difficulty}|{voice}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]


def _build_spoken_teacher_script(tutor_data: dict, difficulty: str) -> str:
    api_key = os.getenv("GEMINI_API_KEY")
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY is not configured.")

    client = genai.Client(api_key=api_key)
    psychology_guide = TEACHER_PSYCHOLOGY_BY_LEVEL[difficulty]

    prompt = f"""
You are a caring, experienced Indian (Kerala) school teacher conducting a one-on-one voice tutoring session.

STRICT GROUNDING RULE:
- Use ONLY the facts, definitions, learning objectives, study material, worked problems, examples, questions, and quiz inside the LOCKED_MATERIAL JSON below.
- NEVER add outside facts, outside formulas, or external examples.

TEACHING STYLE & PSYCHOLOGY:
- {psychology_guide}
- Speak naturally as if talking directly to a student in class (use warm, simple transitions like "Good, now let's look at...", "Let's solve this together step by step", "Remember this important point").
- Follow this exact classroom order:
  1. Warm greeting + Chapter & Topic Introduction
  2. Learning Objectives (tell the student what they will master today)
  3. Core Study Material & Key Points
  4. Step-by-Step Worked Problems (read through the steps clearly so the student can follow along)
  5. Real-World Examples
  6. Quick Recap & Practice Questions / Quiz prompt
- Output PLAIN SPOKEN TEXT ONLY. Do NOT use Markdown, bullet symbols (*, -), hashtags (#), LaTeX, or stage directions like [smiles]. Write symbols as spoken words (e.g., "60 degrees", "triangle A B C", "equals").

LOCKED_MATERIAL:
{json.dumps(tutor_data, indent=2)}
"""

    response = _generate_with_retry(
        client=client,
        contents=[prompt],
        config=types.GenerateContentConfig(
            temperature=0.0,
        ),
    )
    return response.text.strip()


async def get_or_create_voice_lesson(
    syllabus_id: int,
    chapter_name: str,
    level: LevelInput,
    db: Session,
    topic: Optional[str] = None,
    voice: VoiceOption = "female",
    force_regenerate: bool = False,
) -> dict:
    """
    Deterministically returns cached Indian-teacher voice audio + spoken script
    generated strictly from the locked PostgreSQL tutor material.
    """
    difficulty = _normalize_level(level)

    # 1. Strictly fetch locked curriculum data from PostgreSQL
    tutor_obj = get_tutor_material(
        syllabus_id=syllabus_id,
        chapter_name=chapter_name,
        difficulty=difficulty,
        db=db,
        topic=topic,
    )
    tutor_data = tutor_obj.model_dump()
    resolved_topic = tutor_data["topic"]

    # 2. Check deterministic disk cache
    key = _cache_key(syllabus_id, chapter_name, resolved_topic, difficulty, voice)
    audio_path = AUDIO_CACHE_DIR / f"{key}.mp3"
    script_path = AUDIO_CACHE_DIR / f"{key}.txt"

    if audio_path.exists() and script_path.exists() and not force_regenerate:
        return {
            "audio_path": str(audio_path),
            "script": script_path.read_text(encoding="utf-8"),
            "topic": resolved_topic,
            "difficulty": difficulty,
            "voice": INDIAN_TEACHER_VOICES[voice],
            "cached": True,
        }

    # 3. Generate grounded teacher script
    script = _build_spoken_teacher_script(tutor_data, difficulty)
    script_path.write_text(script, encoding="utf-8")

    # 4. Synthesize Indian English neural voice MP3
    voice_name = INDIAN_TEACHER_VOICES[voice]
    rate = VOICE_RATE_BY_LEVEL[difficulty]
    communicate = edge_tts.Communicate(text=script, voice=voice_name, rate=rate)
    await communicate.save(str(audio_path))

    return {
        "audio_path": str(audio_path),
        "script": script,
        "topic": resolved_topic,
        "difficulty": difficulty,
        "voice": voice_name,
        "cached": False,
    }
    

def _scene_audio_filename(
    syllabus_id: int,
    chapter_name: str,
    topic: str,
    difficulty: str,
    voice: str,
    scene_number: int,
    suffix: str = "main",
) -> str:
    raw = (
        f"{syllabus_id}|{chapter_name.strip().lower()}|"
        f"{topic.strip().lower()}|{difficulty}|{voice}|{scene_number}|{suffix}"
    )
    digest = hashlib.sha256(raw.encode("utf-8")).hexdigest()[:16]
    return f"s{syllabus_id}_sc{scene_number:02d}_{suffix}_{digest}.mp3"


async def _ensure_mp3(
    text: str,
    filename: str,
    voice_name: str,
    rate: str,
    force_regenerate: bool = False,
) -> tuple[str, bool]:
    """Synthesizes and caches an MP3 clip if missing. Returns (filename, was_cached)."""
    audio_path = SCENE_AUDIO_DIR / filename
    if audio_path.exists() and not force_regenerate:
        return filename, True

    communicate = edge_tts.Communicate(text=text, voice=voice_name, rate=rate)
    await communicate.save(str(audio_path))
    return filename, False


async def get_or_create_storyboard_playlist(
    syllabus_id: int,
    chapter_name: str,
    level: LevelInput,
    db: Session,
    topic: Optional[str] = None,
    voice: VoiceOption = "female",
    force_regenerate: bool = False,
) -> dict:
    """
    Generates and caches one MP3 per storyboard scene (plus micro-check feedback clips)
    and returns the full synchronized Visual + Audio playlist.
    """
    difficulty = _normalize_level(level)

    # 1. Fetch locked curriculum & storyboard scenes from PostgreSQL
    tutor_obj = get_tutor_material(
        syllabus_id=syllabus_id,
        chapter_name=chapter_name,
        difficulty=difficulty,
        db=db,
        topic=topic,
    )
    tutor_data = tutor_obj.model_dump()
    resolved_topic = tutor_data["topic"]
    scenes = tutor_data.get("storyboard_scenes") or []

    if not scenes:
        raise LookupError(
            "No storyboard_scenes found for this chapter/topic. "
            "Regenerate the chapter with force_regenerate=true first."
        )

    voice_name = INDIAN_TEACHER_VOICES[voice]
    rate = VOICE_RATE_BY_LEVEL[difficulty]

    # Fetch PDF path once before looping over scenes
    pdf_record = db.query(Syllabus).filter(Syllabus.id == syllabus_id).first()
    pdf_path = pdf_record.file_path if pdf_record else None  # use pdf_record.pdf_path if your column is named pdf_path

    playlist_scenes = []
    all_cached = True

    for scene in scenes:
        scene_num = scene["scene_number"]

        image_url = None
        if scene["visual_type"] == "pdf_diagram" and pdf_path:
            page_num = _extract_page_number(scene.get("diagram_hint"))
            if page_num:
                img_file = _ensure_pdf_page_visual(
                    syllabus_id=syllabus_id,
                    pdf_path=pdf_path,
                    page_number=page_num,
                    force_regenerate=force_regenerate,
                )
                if img_file:
                    image_url = f"/pdfs/visuals/{img_file}"

        # Main scene audio
        main_file = _scene_audio_filename(
            syllabus_id, chapter_name, resolved_topic, difficulty, voice, scene_num, "main"
        )
        main_file, was_cached = await _ensure_mp3(
            text=scene["voice_script"],
            filename=main_file,
            voice_name=voice_name,
            rate=rate,
            force_regenerate=force_regenerate,
        )
        all_cached = all_cached and was_cached

        scene_payload = {
            "scene_number": scene_num,
            "stage": scene["stage"],
            "title": scene["title"],
            "visual_type": scene["visual_type"],
            "image_url": image_url,
            "on_screen_keywords": scene.get("on_screen_keywords", []),
            "diagram_hint": scene.get("diagram_hint"),
            "blackboard_steps": scene.get("blackboard_steps", []),
            "voice_script": scene["voice_script"],
            "audio_url": f"/pdfs/audio/scenes/{main_file}",
            "cached": was_cached,
            "micro_check": None,
        }

        # Optional Stage 4 micro-check feedback clips
        mc = scene.get("micro_check")
        if mc:
            ok_file = _scene_audio_filename(
                syllabus_id, chapter_name, resolved_topic, difficulty, voice, scene_num, "mc_ok"
            )
            ok_file, ok_cached = await _ensure_mp3(
                text=mc["correct_voice_feedback"],
                filename=ok_file,
                voice_name=voice_name,
                rate=rate,
                force_regenerate=force_regenerate,
            )

            err_file = _scene_audio_filename(
                syllabus_id, chapter_name, resolved_topic, difficulty, voice, scene_num, "mc_err"
            )
            err_file, err_cached = await _ensure_mp3(
                text=mc["incorrect_voice_feedback"],
                filename=err_file,
                voice_name=voice_name,
                rate=rate,
                force_regenerate=force_regenerate,
            )

            all_cached = all_cached and ok_cached and err_cached
            scene_payload["micro_check"] = {
                "question": mc["question"],
                "options": mc["options"],
                "correct_answer": mc["correct_answer"],
                "correct_voice_feedback": mc["correct_voice_feedback"],
                "incorrect_voice_feedback": mc["incorrect_voice_feedback"],
                "correct_audio_url": f"/pdfs/audio/scenes/{ok_file}",
                "incorrect_audio_url": f"/pdfs/audio/scenes/{err_file}",
            }

        playlist_scenes.append(scene_payload)

    return {
        "syllabus_id": syllabus_id,
        "subject": tutor_data["subject"],
        "chapter": tutor_data["chapter"],
        "topic": resolved_topic,
        "difficulty": difficulty,
        "voice": voice_name,
        "all_cached": all_cached,
        "total_scenes": len(playlist_scenes),
        "scenes": playlist_scenes,
    }
    

def _extract_page_number(diagram_hint: Optional[str]) -> Optional[int]:
    """Extracts the 1-based page number from hints like 'Page 3, triangle equality diagrams'."""
    if not diagram_hint:
        return None
    match = re.search(r"page\s*(\d+)", diagram_hint, re.IGNORECASE)
    return int(match.group(1)) if match else None


def _ensure_pdf_page_visual(
    syllabus_id: int,
    pdf_path: str,
    page_number: int,
    force_regenerate: bool = False,
) -> Optional[str]:
    """Renders and caches a PDF page as PNG in uploads/visuals/. Returns filename."""
    filename = f"s{syllabus_id}_page{page_number}.png"
    out_path = VISUAL_CACHE_DIR / filename

    if out_path.exists() and not force_regenerate:
        return filename

    if not Path(pdf_path).exists():
        return None

    with fitz.open(pdf_path) as doc:
        page_index = page_number - 1
        if page_index < 0 or page_index >= len(doc):
            return None
        pix = doc[page_index].get_pixmap(dpi=150)
        pix.save(str(out_path))

    return filename