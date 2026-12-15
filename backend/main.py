from fastapi import FastAPI
from db.postgres_db import Base, engine

# Ensures table is registered
from models.syllabus import Syllabus  
from models.study_material import ChapterStudyMaterial
from fastapi.middleware.cors import CORSMiddleware


Base.metadata.create_all(bind=engine)

app = FastAPI()

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

from routes.syllabus_ingestion_router import router as syllabus_upload

app.include_router(syllabus_upload)