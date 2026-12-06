from pathlib import Path
import csv
import io
import re
import shutil
import subprocess
import tempfile

import pdfplumber
from .store import atomic_write
from .timing import timed

def language_hint(text):
    ja = len(re.findall(r"[\u3040-\u30ff\u3400-\u9fff]", text))
    latin = len(re.findall(r"[A-Za-z]", text))
    if ja > 10 and latin > max(20, ja):
        return "mixed"
    if ja > 5:
        return "ja"
    if latin > 10:
        return "en_candidate"
    return "unknown"

@timed("ocr")
def ocr_page(path, page_index, config):
    """Call Tesseract as an argument array, without a shell or cloud service."""
    executable = config.get("tesseract_cmd") or shutil.which("tesseract")
    if not executable:
        raise RuntimeError("OCRにはTesseractとeng/jpnの言語データが必要です")
    import pypdfium2 as pdfium
    with tempfile.TemporaryDirectory() as temp:
        image_path = Path(temp) / "page.png"
        with pdfium.PdfDocument(path) as document:
            page = document[page_index]
            bitmap = page.render(scale=config["ocr_dpi"] / 72)
            bitmap.to_pil().save(image_path)
            bitmap.close()
            page.close()
        result = subprocess.run([executable, str(image_path), "stdout", "-l", config["ocr_languages"],
                                 "--psm", "3"], capture_output=True, timeout=120)
        if result.returncode:
            raise RuntimeError("Tesseract失敗: " + result.stderr.decode("utf-8", errors="replace")[-600:])
        return result.stdout.decode("utf-8", errors="replace").strip()

def table_csv(rows):
    out = io.StringIO(newline="")
    csv.writer(out).writerows([[c or "" for c in row] for row in rows])
    return out.getvalue()

@timed("extract")
def extract_pdf(path, output, config, columns=1):
    pages = []
    warnings = []
    with pdfplumber.open(path) as pdf:
        if len(pdf.pages) > config["max_pages"]:
            raise ValueError("ページ数の上限を超えました")
        if not pdf.pages:
            raise ValueError("ページがないPDFです")
        for index, page in enumerate(pdf.pages):
            number = index + 1
            page_warnings = []
            if columns == 2:
                midpoint = (page.bbox[0] + page.bbox[2]) / 2
                left = page.crop((page.bbox[0], page.bbox[1], midpoint, page.bbox[3]))
                right = page.crop((midpoint, page.bbox[1], page.bbox[2], page.bbox[3]))
                text = (left.extract_text() or "") + "\n\n" + (right.extract_text() or "")
                page_warnings.append("two_column_manual_layout_check")
            else:
                text = page.extract_text() or ""
            text = text.replace("\x00", "").strip()
            method = "embedded_text"
            if config["ocr"] == "always" or (len(text) < config["min_page_chars"] and config["ocr"] == "auto"):
                try:
                    ocr_text = ocr_page(path, index, config)
                    if ocr_text:
                        text = ocr_text
                        method = "ocr"
                    page_warnings.append("ocr_requires_visual_check")
                except Exception as exc:
                    page_warnings.append("ocr_failed: " + str(exc))
            if len(text) < config["min_page_chars"]:
                page_warnings.append("insufficient_text")
            if page.images:
                page_warnings.append("contains_images_or_charts_not_interpreted")
            if "\ufffd" in text or "(cid:" in text:
                page_warnings.append("possible_broken_character_encoding")
            tables = []
            try:
                for table_index, table in enumerate(page.find_tables(), 1):
                    rows = table.extract()
                    if not rows:
                        continue
                    name = f"tables/page_{number:04d}_table_{table_index:02d}.csv"
                    atomic_write(Path(output) / name, table_csv(rows))
                    tables.append({"id": f"p{number}-t{table_index}", "page": number,
                                   "bbox": list(table.bbox), "rows": rows, "csv_path": name})
            except Exception as exc:
                page_warnings.append("table_extraction_failed: " + str(exc))
            if method == "ocr":
                page_warnings.append("scanned_tables_not_structured")
            pages.append({"page": number, "text": text, "language_hint": language_hint(text),
                          "method": method, "tables": tables, "warnings": page_warnings})
            warnings.extend(f"p{number}: {w}" for w in page_warnings)
    return {"pages": pages, "warnings": warnings,
            "language_hint": language_hint("\n".join(p["text"] for p in pages)),
            "page_count": len(pages), "page_numbering": "PDF physical pages, 1-based"}
