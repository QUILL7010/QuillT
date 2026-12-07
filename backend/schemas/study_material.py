from datetime import datetime
from typing import Literal, Optional

from pydantic import BaseModel, ConfigDict, Field

DifficultyLevel = Literal["easy", "medium", "hard"]


class QuestionItem(BaseModel):
    question: str
    answer: str
    concept: str
    difficulty: DifficultyLevel


class ExampleItem(BaseModel):
    topic: str
    example: str
    explanation: str
    difficulty: DifficultyLevel


class QuizItem(BaseModel):
    question: str
    options: list[str]
    correct_answer: str
    explanation: str
    difficulty: DifficultyLevel


class LeveledStudyPack(BaseModel):
    """Tailored content for one ability level (easy, medium, or hard)."""
    difficulty: DifficultyLevel
    study_material: str
    questions: list[QuestionItem]
    examples: list[ExampleItem]
    quiz: list[QuizItem]


class TopicStudyUnit(BaseModel):
    """Complete mapped unit for a single topic across all 3 ability levels."""
    subject: str
    chapter: str
    topic: str
    learning_objectives: list[str]
    by_difficulty: dict[DifficultyLevel, LeveledStudyPack]

class DifficultyTracks(BaseModel):
    easy: LeveledStudyPack
    medium: LeveledStudyPack
    hard: LeveledStudyPack


class TopicStudyUnit(BaseModel):
    """Complete mapped unit for a single topic across all 3 ability levels."""
    subject: str
    chapter: str
    topic: str
    learning_objectives: list[str]
    by_difficulty: DifficultyTracks


class GeminiChapterCurriculumOutput(BaseModel):
    """Strict schema returned by Gemini during ingestion/mapping."""
    subject: str
    chapter: str
    topics: list[TopicStudyUnit]


class GenerateMaterialRequest(BaseModel):
    chapter_name: str = Field(..., examples=["Equal Triangles"])
    num_questions_per_level: int = Field(default=3, ge=1, le=10)
    num_examples_per_level: int = Field(default=2, ge=1, le=8)
    num_quiz_per_level: int = Field(default=3, ge=1, le=10)
    force_regenerate: bool = False


class TutorFetchRequest(BaseModel):
    """Strict read-only lookup payload for the AI Tutor."""
    chapter_name: str
    topic: Optional[str] = None
    difficulty: DifficultyLevel = "medium"


class StudyMaterialResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: int
    syllabus_id: int
    subject: str
    chapter_name: str
    page_range: Optional[str] = None
    learning_objectives: list[str]
    topics: list[TopicStudyUnit]
    created_at: Optional[datetime] = None


class TutorMaterialResponse(BaseModel):
    """Exact mapped output returned every time the student opens AI Tutor."""
    syllabus_id: int
    subject: str
    chapter: str
    topic: str
    difficulty: DifficultyLevel
    learning_objectives: list[str]
    study_material: str
    questions: list[QuestionItem]
    examples: list[ExampleItem]
    quiz: list[QuizItem]
    

class DetectedChapter(BaseModel):
    chapter_name: str
    start_page: int
    end_page: int


class ChapterListOutput(BaseModel):
    """Strict schema for Gemini to extract chapters and page ranges from any PDF."""
    chapters: list[DetectedChapter]


class WorkedProblem(BaseModel):
    """Step-by-step solved problem in a teacher's voice."""
    title: str
    problem_statement: str
    given: list[str]
    steps: list[str]
    final_answer: str
    difficulty: DifficultyLevel


class LeveledStudyPack(BaseModel):
    """Tailored teacher-led lesson pack for one ability level."""
    difficulty: DifficultyLevel
    topic_introduction: str
    study_material: str
    key_points: list[str]
    worked_problems: list[WorkedProblem]
    questions: list[QuestionItem]
    examples: list[ExampleItem]
    quiz: list[QuizItem]


class GeminiChapterCurriculumOutput(BaseModel):
    """Strict schema returned by Gemini during ingestion/mapping."""
    subject: str
    chapter: str
    chapter_introduction: str
    topics: list[TopicStudyUnit]


class GenerateMaterialRequest(BaseModel):
    chapter_name: str = Field(..., examples=["Equal Triangles"])
    num_worked_problems_per_level: int = Field(default=3, ge=1, le=8)
    num_questions_per_level: int = Field(default=3, ge=1, le=10)
    num_examples_per_level: int = Field(default=2, ge=1, le=8)
    num_quiz_per_level: int = Field(default=3, ge=1, le=10)
    force_regenerate: bool = False


class StudyMaterialResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    syllabus_id: int
    subject: str
    chapter_name: str
    chapter_introduction: Optional[str] = None
    page_range: Optional[str] = None
    learning_objectives: list[str]
    topics: list[TopicStudyUnit]
    created_at: Optional[datetime] = None


class TutorMaterialResponse(BaseModel):
    """Exact teacher-flow output returned every time the student opens AI Tutor."""
    syllabus_id: int
    subject: str
    chapter: str
    chapter_introduction: str
    topic: str
    difficulty: DifficultyLevel
    learning_objectives: list[str]
    topic_introduction: str
    study_material: str
    key_points: list[str]
    worked_problems: list[WorkedProblem]
    questions: list[QuestionItem]
    examples: list[ExampleItem]
    quiz: list[QuizItem]