from types import SimpleNamespace
from document_reader import read_document


def test_read_plain_text(tmp_path):
    path = tmp_path / "note.txt"
    path.write_text("Office memorandum content", encoding="utf-8")
    config = SimpleNamespace(SARVAM_OCR_ENABLED=False, SARVAM_API_KEY="", SARVAM_LANGUAGE="en-IN", SARVAM_OCR_TIMEOUT_SECONDS=10)
    result = read_document(str(path), "note.txt", config)
    assert result.text == "Office memorandum content"
    assert result.method == "plain-text"
    assert len(result.sha256) == 64
