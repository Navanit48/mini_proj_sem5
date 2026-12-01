"""Run native PDF and Paddle inference in a bounded child process."""

import json
import subprocess
import sys
import tempfile
from pathlib import Path
from threading import BoundedSemaphore

from app.services.ocr_service import OCRProcessingError, extract_text_from_document


# An Intel laptop can fit one native inference process reliably.
_worker_slot = BoundedSemaphore(1)


def extract_in_worker(file_bytes: bytes, file_type: str, max_pdf_pages: int = 1):
    if not _worker_slot.acquire(timeout=120):
        raise OCRProcessingError("OCR worker is busy")
    try:
        with tempfile.TemporaryDirectory(prefix="aidflow-ocr-") as scratch:
            output = Path(scratch) / "result.json"
            subprocess.run(
                [sys.executable, "-m", "app.services.ocr_worker", file_type, str(max_pdf_pages), str(output)],
                input=file_bytes, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                timeout=150, check=True,
            )
            return json.loads(output.read_text(encoding="utf-8"))
    finally:
        _worker_slot.release()


if __name__ == "__main__":
    mime, pages, output_path = sys.argv[1:]
    result = extract_text_from_document(sys.stdin.buffer.read(), mime, int(pages))
    Path(output_path).write_text(json.dumps(result), encoding="utf-8")
