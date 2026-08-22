import csv
import hashlib
import io
import json
import mimetypes
import time
import zipfile
from dataclasses import dataclass
from pathlib import Path

import requests
from docx import Document
try:
    from pypdf import PdfReader
except ImportError:  # Compatibility with older projects
    from PyPDF2 import PdfReader


class DocumentReadError(RuntimeError):
    pass


@dataclass
class ReadResult:
    text: str
    method: str
    page_count: int | None
    sha256: str
    mime_type: str
    warnings: list[str]


def file_sha256(filepath: str) -> str:
    digest = hashlib.sha256()
    with open(filepath, "rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _decode_text(filepath: str) -> str:
    raw = Path(filepath).read_bytes()
    for encoding in ("utf-8-sig", "utf-8", "utf-16", "cp1252", "latin-1"):
        try:
            return raw.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise DocumentReadError("The text file encoding could not be recognized.")


def _read_csv(filepath: str) -> str:
    text = _decode_text(filepath)
    rows = list(csv.reader(io.StringIO(text)))
    return "\n".join(" | ".join(cell.strip() for cell in row) for row in rows)


def _read_docx(filepath: str) -> str:
    doc = Document(filepath)
    parts = [p.text for p in doc.paragraphs if p.text.strip()]
    for table in doc.tables:
        for row in table.rows:
            parts.append(" | ".join(cell.text.strip() for cell in row.cells))
    return "\n".join(parts)


def _read_pdf_text(filepath: str) -> tuple[str, int]:
    reader = PdfReader(filepath)
    parts = []
    for index, page in enumerate(reader.pages, start=1):
        extracted = page.extract_text() or ""
        if extracted.strip():
            parts.append(f"\n--- Page {index} ---\n{extracted.strip()}")
    return "\n".join(parts).strip(), len(reader.pages)


def _content_from_download(payload: bytes, content_type: str = "") -> str:
    if payload[:2] == b"PK" or "zip" in content_type.lower():
        with zipfile.ZipFile(io.BytesIO(payload)) as archive:
            names = sorted(
                name for name in archive.namelist()
                if not name.endswith("/") and Path(name).suffix.lower() in {".md", ".txt", ".html", ".json"}
            )
            output = []
            for name in names:
                raw = archive.read(name)
                decoded = raw.decode("utf-8", errors="replace")
                if name.lower().endswith(".json"):
                    try:
                        decoded = json.dumps(json.loads(decoded), ensure_ascii=False, indent=2)
                    except json.JSONDecodeError:
                        pass
                output.append(f"\n--- {name} ---\n{decoded}")
            if not output:
                raise DocumentReadError("Sarvam OCR completed but its archive contained no readable output.")
            return "\n".join(output).strip()
    return payload.decode("utf-8", errors="replace").strip()


def sarvam_ocr(filepath: str, filename: str, api_key: str, language: str, timeout_seconds: int) -> str:
    if not api_key:
        raise DocumentReadError("The document needs OCR, but SARVAM_API_KEY is not configured.")

    try:
        from sarvamai import SarvamAI
        from sarvamai.core.api_error import ApiError
    except ImportError as exc:
        raise DocumentReadError("The sarvamai package is required for OCR.") from exc

    mime_type = mimetypes.guess_type(filename)[0] or "application/octet-stream"
    client = SarvamAI(api_subscription_key=api_key)
    try:
        with open(filepath, "rb") as handle:
            job = client.doc_ai.digitise(
                file=[(filename, handle, mime_type)],
                language=language,
                output_format="md",
            )

        terminal = {"completed", "partially_completed", "failed", "rejected"}
        deadline = time.monotonic() + timeout_seconds
        status = None
        while time.monotonic() < deadline:
            status = client.doc_ai.get_status(job_id=job.job_id)
            state = str(status.status).lower()
            if state in terminal:
                break
            time.sleep(3)
        else:
            raise DocumentReadError("Sarvam OCR timed out before the job completed.")

        state = str(status.status).lower()
        if state not in {"completed", "partially_completed"}:
            raise DocumentReadError(f"Sarvam OCR ended with status: {state}")

        download = client.doc_ai.get_download_url(job_id=job.job_id)
        response = requests.request(
            getattr(download, "method", "GET") or "GET",
            download.url,
            timeout=60,
        )
        response.raise_for_status()
        text = _content_from_download(response.content, response.headers.get("Content-Type", ""))
        if not text.strip():
            raise DocumentReadError("Sarvam OCR returned empty text.")
        return text
    except ApiError as exc:
        raise DocumentReadError(f"Sarvam OCR API error: {exc.status_code} {exc.body}") from exc
    except requests.RequestException as exc:
        raise DocumentReadError(f"Could not download Sarvam OCR output: {exc}") from exc


def read_document(filepath: str, original_filename: str, config) -> ReadResult:
    suffix = Path(original_filename).suffix.lower()
    mime_type = mimetypes.guess_type(original_filename)[0] or "application/octet-stream"
    warnings: list[str] = []
    page_count = None

    if suffix == ".pdf":
        try:
            text, page_count = _read_pdf_text(filepath)
        except Exception as exc:
            raise DocumentReadError(f"The PDF could not be read: {exc}") from exc
        if len(text.strip()) >= 80:
            method = "pdf-text"
        elif config.SARVAM_OCR_ENABLED:
            if page_count and page_count > 10:
                raise DocumentReadError(
                    "This scanned PDF has more than 10 pages. Split it into batches of at most 10 pages for OCR."
                )
            text = sarvam_ocr(
                filepath, original_filename, config.SARVAM_API_KEY,
                config.SARVAM_LANGUAGE, config.SARVAM_OCR_TIMEOUT_SECONDS,
            )
            method = "sarvam-ocr"
            warnings.append("Local PDF extraction found little text, so OCR was used.")
        else:
            raise DocumentReadError("No selectable text was found and OCR is disabled.")
    elif suffix in {".png", ".jpg", ".jpeg"}:
        if not config.SARVAM_OCR_ENABLED:
            raise DocumentReadError("Image reading requires SARVAM_OCR_ENABLED=true.")
        text = sarvam_ocr(
            filepath, original_filename, config.SARVAM_API_KEY,
            config.SARVAM_LANGUAGE, config.SARVAM_OCR_TIMEOUT_SECONDS,
        )
        method = "sarvam-ocr"
        page_count = 1
    elif suffix == ".docx":
        text = _read_docx(filepath)
        method = "docx"
    elif suffix == ".csv":
        text = _read_csv(filepath)
        method = "csv"
    elif suffix in {".txt", ".md"}:
        text = _decode_text(filepath)
        method = "plain-text"
    else:
        raise DocumentReadError(f"Unsupported file type: {suffix or 'no extension'}")

    if not text.strip():
        raise DocumentReadError("No readable text was extracted from the file.")

    return ReadResult(
        text=text.strip(), method=method, page_count=page_count,
        sha256=file_sha256(filepath), mime_type=mime_type, warnings=warnings,
    )
