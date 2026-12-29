"""Opt in with AIDFLOW_TEST_PADDLE=1 when the OCR models are available."""

import io
import os
import unittest

from PIL import Image, ImageDraw, ImageFont

from app.services.document_verifier import verify_extracted_document
from app.services.groq_extractor import regex_extract_fields
from app.services.ocr_service import preprocess_image_bytes
from app.services.ocr_worker import extract_in_worker


class ScanSizeTests(unittest.TestCase):
    def test_full_page_is_resized_before_inference(self):
        page = Image.new("RGB", (1654, 2339), "white")
        buffer = io.BytesIO()
        page.save(buffer, format="PNG")
        processed = preprocess_image_bytes(buffer.getvalue())
        with Image.open(io.BytesIO(processed)) as raster:
            self.assertEqual(raster.size, (849, 1200))


@unittest.skipUnless(os.getenv("AIDFLOW_TEST_PADDLE") == "1", "requires native Paddle models")
class ScannedDocumentTests(unittest.TestCase):
    def test_native_inference_and_profile_mismatch(self):
        image = Image.new("RGB", (1080, 720), "white")
        draw = ImageDraw.Draw(image)
        font = ImageFont.load_default(size=36)
        lines = ["SYNTHETIC TEST ONLY", "INCOME CERTIFICATE", "Name: Asha Rao",
                 "Annual Income: 120000", "State: Kerala"]
        for i, line in enumerate(lines):
            draw.text((95, 60 + i * 83), line, font=font, fill="black")

        for fmt, mime in (("PNG", "image/png"), ("JPEG", "image/jpeg"), ("PDF", "application/pdf")):
            with self.subTest(fmt=fmt):
                buffer = io.BytesIO()
                if fmt == "PDF":
                    page = Image.new("RGB", (1654, 2339), "white")
                    page.paste(image, (160, 250))
                    page.save(buffer, format=fmt, resolution=200, quality=91)
                else:
                    image.save(buffer, format=fmt, quality=91)
                text, confidence = extract_in_worker(buffer.getvalue(), mime)
                self.assertGreater(confidence, 0.8)
                fields = regex_extract_fields(text, "income_certificate")
                self.assertEqual(fields["annual_income"], 120000)
                result = verify_extracted_document(
                    "income_certificate", fields,
                    {"full_name": "Asha Rao", "annual_income": 850000}, confidence,
                )
                self.assertEqual(result["verification_status"], "mismatch")
