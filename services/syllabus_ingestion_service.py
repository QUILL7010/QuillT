import re
from collections import defaultdict

import pymupdf
from fastapi import UploadFile
from sqlalchemy.orm import Session

from helpers.syllabus_ingestion_helper import (
    clean_pdf_text,
    page_has_content_images,
    parse_filename_metadata,
    remove_file_safely,
    save_file_to_disk,
    validate_and_merge_metadata,
    validate_file_size,
)
from models.syllabus import Syllabus

UPLOAD_DIR = "uploads"

# Matches CBSE item codes (including minor PDF typos like SAS21M6N0308 or SAS21M06N010)
QUESTION_CODE_RE = re.compile(r"\bSAS\d{2}[A-Z0-9]{6,10}\b")


def _extract_test_item_contexts(pages: list[dict]) -> dict[str, dict]:
    """Maps each Question Code from test-item pages to its page number, image flag, and raw block."""
    contexts: dict[str, dict] = {}

    for page in pages:
        text = page["text"]
        if "Item Number" in text and "Question Code" in text:
            continue  # Skip Scoring Key pages

        matches = list(QUESTION_CODE_RE.finditer(text))
        for idx, match in enumerate(matches):
            code = match.group(0)
            start = max(0, match.start() - 350)
            end = matches[idx + 1].start() if idx + 1 < len(matches) else len(text)
            snippet = text[start:end].strip()

            contexts[code] = {
                "page_number": page["page_number"],
                "has_images": page["has_images"],
                "question_snippet": snippet,
            }

    return contexts


def _parse_scoring_key_items(full_text: str) -> list[dict]:
    """Extracts structured question metadata & answers from Scoring Key blocks."""
    items: list[dict] = []
    blocks = re.split(r"(?=Item Number\s*\n)", full_text)

    field_patterns = {
        "item_number": r"Item Number\s*\n(.*?)\n(?=Question Code)",
        "question_code": r"Question Code\s*\n(.*?)\n(?=Grade & Chapter Name)",
        "grade_chapter": r"Grade & Chapter Name\s*\n(.*?)\n(?=Concept\s*\|\s*Sub-concept)",
        "concept_subconcept": r"Concept\s*\|\s*Sub-concept\s*\n(.*?)\n(?=Competency)",
        "competency": r"Competency\s*\n(.*?)\n(?=Item Type)",
        "item_type": r"Item Type\s*\n(.*?)\n(?=Full Credit)",
        "full_credit": r"Full Credit \(Full Score\)\s*\n(.*?)\n(?=Partial Credit|No Credit)",
        "partial_credit": r"Partial Credit \(Partial Score\)\s*\n(.*?)\n(?=No Credit)",
    }

    for block in blocks:
        if "Question Code" not in block or "Grade & Chapter Name" not in block:
            continue

        extracted = {}
        for key, pattern in field_patterns.items():
            m = re.search(pattern, block, flags=re.DOTALL)
            extracted[key] = re.sub(r"\s+", " ", m.group(1)).strip() if m else None

        if not extracted.get("question_code"):
            continue

        # Split "Grade 6 | Knowing Our Numbers"
        chapter_name = extracted["grade_chapter"] or ""
        if "|" in chapter_name:
            chapter_name = chapter_name.split("|", 1)[1].strip()

        # Split "Numbers | Large Numbers in Practice"
        concept_raw = extracted["concept_subconcept"] or ""
        if "|" in concept_raw:
            concept, sub_concept = [p.strip() for p in concept_raw.split("|", 1)]
        else:
            concept, sub_concept = concept_raw.strip(), ""

        items.append(
            {
                "item_number": extracted["item_number"],
                "question_code": extracted["question_code"],
                "chapter": chapter_name,
                "concept": concept,
                "sub_concept": sub_concept,
                "competency": extracted["competency"],
                "item_type": extracted["item_type"],
                "full_credit_answer": extracted["full_credit"],
                "partial_credit_answer": extracted["partial_credit"],
            }
        )

    return items


def _build_syllabus_tree(question_bank: list[dict]) -> dict:
    """Builds Option A: deduplicated Chapter -> Concept -> Sub-concept hierarchy."""
    chapters_map: dict[str, dict[str, set[str]]] = defaultdict(lambda: defaultdict(set))
    chapter_counts: dict[str, int] = defaultdict(int)

    for q in question_bank:
        chapter = q["chapter"] or "Uncategorized"
        concept = q["concept"] or "General"
        sub_concept = q["sub_concept"]
        chapter_counts[chapter] += 1
        if sub_concept:
            chapters_map[chapter][concept].add(sub_concept)
        else:
            chapters_map[chapter][concept]

    chapters_list = []
    for idx, (chapter_name, concepts_dict) in enumerate(chapters_map.items(), start=1):
        chapters_list.append(
            {
                "chapter_number": idx,
                "chapter_name": chapter_name,
                "total_questions": chapter_counts[chapter_name],
                "concepts": [
                    {
                        "concept": concept_name,
                        "sub_concepts": sorted(list(sub_set)),
                    }
                    for concept_name, sub_set in concepts_dict.items()
                ],
            }
        )

    return {
        "total_chapters": len(chapters_list),
        "total_questions": len(question_bank),
        "chapters": chapters_list,
    }


def process_and_save_syllabus(
    file: UploadFile,
    db: Session,
    manual_metadata: dict[str, str | None] | None = None,
) -> Syllabus:
    file_size = validate_file_size(file.file)
    parsed = parse_filename_metadata(file.filename)
    metadata = validate_and_merge_metadata(parsed, manual_metadata)
    
    file_path = save_file_to_disk(UPLOAD_DIR, file.filename, file.file)    


    try:
        pages_data: list[dict] = []
        with pymupdf.open(file_path) as doc:
            page_count = len(doc)
            for idx, page in enumerate(doc, start=1):
                raw_page_text = page.get_text("text", sort=True)
                cleaned_page_text = clean_pdf_text(raw_page_text)
                pages_data.append(
                    {
                        "page_number": idx,
                        "text": cleaned_page_text,
                        "has_images": page_has_content_images(page),
                    }
                )

        full_cleaned_text = "\n\n".join(p["text"] for p in pages_data if p["text"])
        if len(full_cleaned_text) < 50:
            raise ValueError("Scanned or empty PDF detected: no readable text layer found.")

        # Build Option B (Question Bank) + link test-item page/image context
        scoring_items = _parse_scoring_key_items(full_cleaned_text)
        test_contexts = _extract_test_item_contexts(pages_data)

        question_bank = []
        for item in scoring_items:
            ctx = test_contexts.get(item["question_code"], {})
            item["page_number"] = ctx.get("page_number")
            item["has_images"] = ctx.get("has_images", False)
            item["question_snippet"] = ctx.get("question_snippet")
            question_bank.append(item)

        # Build Option A (Syllabus Tree)
        structured_data = _build_syllabus_tree(question_bank)

    except Exception as e:
        remove_file_safely(file_path)
        raise ValueError(f"PDF ingestion failed: {str(e)}")

    try:
        pdf_record = Syllabus(
            filename=file.filename,
            file_path=file_path,
            file_size_bytes=file_size,
            page_count=page_count,
            board=metadata["board"],
            grade=metadata["grade"],
            subject=metadata["subject"],
            academic_year=metadata["academic_year"],
            status="completed",
            extracted_text=full_cleaned_text,
            structured_data=structured_data,
            question_bank=question_bank,
        )
        db.add(pdf_record)
        db.commit()
        db.refresh(pdf_record)
        return pdf_record
    except Exception as e:
        db.rollback()
        remove_file_safely(file_path)
        raise RuntimeError(f"Database save failed: {str(e)}")


def get_all_syllabi(db: Session) -> list[Syllabus]:
    return db.query(Syllabus).order_by(Syllabus.id.desc()).all()


def get_syllabus_by_id(db: Session, syllabus_id: int) -> Syllabus | None:
    return db.query(Syllabus).filter(Syllabus.id == syllabus_id).first()