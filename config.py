import os
from pathlib import Path
from dotenv import load_dotenv

load_dotenv()

BASE_DIR = Path(__file__).resolve().parent

class Config:
    SECRET_KEY = os.getenv("FLASK_SECRET_KEY", "change-this-in-production")
    UPLOAD_FOLDER = os.getenv("UPLOAD_FOLDER", str(BASE_DIR / "uploads"))
    MAX_CONTENT_LENGTH = int(os.getenv("MAX_FILE_SIZE_MB", "10")) * 1024 * 1024

    SARVAM_API_KEY = os.getenv("SARVAM_API_KEY", "")
    SARVAM_MODEL = os.getenv("SARVAM_MODEL", "sarvam-105b")
    SARVAM_LANGUAGE = os.getenv("SARVAM_LANGUAGE", "en-IN")
    SARVAM_OCR_ENABLED = os.getenv("SARVAM_OCR_ENABLED", "true").lower() == "true"
    SARVAM_OCR_TIMEOUT_SECONDS = int(os.getenv("SARVAM_OCR_TIMEOUT_SECONDS", "180"))

    NOTION_TOKEN = os.getenv("NOTION_TOKEN", "")
    NOTION_VERSION = os.getenv("NOTION_VERSION", "2026-03-11")
    DOCUMENTS_DB_ID = os.getenv("DOCUMENTS_DB_ID", "")
    RUNLOGS_DB_ID = os.getenv("RUNLOGS_DB_ID", "")
    APPROVALS_DB_ID = os.getenv("APPROVALS_DB_ID", "")
    DOCUMENTS_DATA_SOURCE_ID = os.getenv("DOCUMENTS_DATA_SOURCE_ID", "")
    RUNLOGS_DATA_SOURCE_ID = os.getenv("RUNLOGS_DATA_SOURCE_ID", "")
    APPROVALS_DATA_SOURCE_ID = os.getenv("APPROVALS_DATA_SOURCE_ID", "")
    AUTO_BOOTSTRAP_NOTION = os.getenv("AUTO_BOOTSTRAP_NOTION", "true").lower() == "true"

    APP_API_KEY = os.getenv("APP_API_KEY", "")
    KEEP_FAILED_UPLOADS = os.getenv("KEEP_FAILED_UPLOADS", "false").lower() == "true"
    ALLOW_DUPLICATE_UPLOADS = os.getenv("ALLOW_DUPLICATE_UPLOADS", "false").lower() == "true"
    MAX_ANALYSIS_CHARS = int(os.getenv("MAX_ANALYSIS_CHARS", "80000"))
    MAX_NOTION_TEXT_CHARS = int(os.getenv("MAX_NOTION_TEXT_CHARS", "90000"))
