import os
import re
import shutil
import uuid
from typing import BinaryIO

MAX_FILE_SIZE_BYTES = 20 * 1024 * 1024  # 20 MB

LIGATURE_MAP = {
    # --- Core Fixes ---
    "\x00": "",
    "\u03d0": "f",    # ϐ -> f (e.g., ϐirst -> first, ϐigure -> figure, ϐloor -> floor)
    "\ufb00": "ff",   # ﬀ -> ff
    "\ufb01": "fi",   # ﬁ -> fi
    "\ufb02": "fl",   # ﬂ -> fl
    "\ufb03": "ffi",  # ﬃ -> ffi
    "\ufb04": "ffl",  # ﬄ -> ffl

    # --- Punctuation & Glyphs ---
    "Ÿ": "-",         # Broken bullet glyph
    "\u2212": "-",    # Math minus sign
    "\u2013": "-",    # En-dash
    "\u2014": "—",    # Em-dash
    "\u2018": "'",    # Left single quote
    "\u2019": "'",    # Right single quote
    "\u201c": '"',    # Left double quote
    "\u201d": '"',    # Right double quote

    # --- Other Common PDF Extraction Artifacts ---
    "\u0152": "OE",   # Œ
    "\u0153": "oe",   # œ
    "\u00c6": "AE",   # Æ
    "\u00e6": "ae",   # æ
    "\ufb05": "st",   # ﬅ
    "\ufb06": "st",   # ﬆ
}

NOISE_PATTERNS = [
    # --- Repeated Headers & Footers ---
    r"CENTRAL BOARD OF SECONDARY EDUCATION",
    r"Copyright\s*\(c\)\s*\d{4}.*?All Rights Reserved",
    r"Curriculum Aligned\s*Competency Based Test Items",
    r"^Page\s+\d+\s*$",
    r"_{5,}",                                        # Long answer-blank underscore lines
    r"^Mathematics\s*$",                             # Floating subject header
    r"^Class\s*\d+\s*[-−–]\s*Chapter\s*\d+\s*$",     # Repeated chapter header
    r"^Class\s*[-−–]?\s*\d+\s*$",                    # Floating class header

    # --- Garbled Hindi Header Text ---
    r"क¤.*बोडª",
    r".*मा[Åयि]+मक.*",
    r"^[क¤ þीय]+.*बोडª$",

    # --- Table Leader Dots ---
    r"^\.{4,}.*$",                                   # Dotted leader lines from TOC
]


def get_file_size(file_obj: BinaryIO) -> int:
    file_obj.seek(0, os.SEEK_END)
    size = file_obj.tell()
    file_obj.seek(0)
    return size


def validate_file_size(file_obj: BinaryIO, max_bytes: int = MAX_FILE_SIZE_BYTES) -> int:
    size = get_file_size(file_obj)
    if size == 0:
        raise ValueError("Uploaded PDF file is empty.")
    if size > max_bytes:
        raise ValueError(f"File exceeds maximum allowed size of {max_bytes // (1024 * 1024)} MB.")
    return size


def parse_filename_metadata(filename: str) -> dict[str, str | None]:
    """Parses BOARD-GRADE-SUBJECT-YEAR.pdf (e.g., CBSE-06-MATHS-2026.pdf)."""
    stem = os.path.splitext(filename)[0]
    parts = stem.split("-")
    if len(parts) >= 4:
        return {
            "board": parts[0].upper(),
            "grade": parts[1].lstrip("0") or parts[1],
            "subject": parts[2].upper(),
            "academic_year": parts[3],
        }
    return {"board": None, "grade": None, "subject": None, "academic_year": None}


def validate_and_merge_metadata(
    parsed: dict[str, str | None],
    manual: dict[str, str | None] | None = None,
) -> dict[str, str]:
    """Ensures filename has valid metadata and any manual fields match it exactly."""
    if not all(parsed.values()):
        raise ValueError(
            "Invalid filename format. Expected: BOARD-GRADE-SUBJECT-YEAR.pdf "
            "(e.g., CBSE-05-ENGLISH-2027.pdf)"
        )

    manual = manual or {}
    mismatches = []

    checks = {
        "board": (parsed["board"], (manual.get("board") or "").strip().upper()),
        "grade": (parsed["grade"], (manual.get("grade") or "").strip().lstrip("0")),
        "subject": (parsed["subject"], (manual.get("subject") or "").strip().upper()),
        "academic_year": (parsed["academic_year"], (manual.get("academic_year") or "").strip()),
    }

    for field, (expected, provided) in checks.items():
        if provided and provided != expected:
            mismatches.append(f"{field} (expected '{expected}', got '{provided}')")

    if mismatches:
        raise ValueError(
            "Manual metadata does not match filename: " + ", ".join(mismatches)
        )

    return {
        "board": parsed["board"],
        "grade": parsed["grade"],
        "subject": parsed["subject"],
        "academic_year": parsed["academic_year"],
    }


def save_file_to_disk(upload_dir: str, original_filename: str, file_obj: BinaryIO) -> str:
    os.makedirs(upload_dir, exist_ok=True)

    for existing_file in os.listdir(upload_dir):
        if existing_file.lower().endswith(f"_{original_filename.lower()}"):
            raise FileExistsError(f"File '{original_filename}' already exists in uploads.")

    unique_filename = f"{str(uuid.uuid4())[:8]}_{original_filename}"
    file_path = os.path.join(upload_dir, unique_filename)

    with open(file_path, "wb") as buffer:
        shutil.copyfileobj(file_obj, buffer)

    return file_path


def remove_file_safely(file_path: str) -> None:
    if os.path.exists(file_path):
        os.remove(file_path)


def clean_pdf_text(raw_text: str) -> str:
    text = raw_text
    for bad, good in LIGATURE_MAP.items():
        text = text.replace(bad, good)

    for pattern in NOISE_PATTERNS:
        text = re.sub(pattern, "", text, flags=re.IGNORECASE | re.MULTILINE)

    # Collapse excessive spaces and blank lines
    text = re.sub(r"[ \t]{2,}", " ", text)
    text = re.sub(r"\n{3,}", "\n\n", text)
    return text.strip()


def page_has_content_images(page) -> bool:
    """Returns True if the page has figures/diagrams larger than small header logos."""
    for img in page.get_image_info():
        if img.get("width", 0) > 150 and img.get("height", 0) > 100:
            return True
    return False