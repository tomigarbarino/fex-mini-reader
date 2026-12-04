from __future__ import annotations

import os
import re
import shutil
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory

from werkzeug.datastructures import FileStorage

from .corrections import normalize_cuit

MAX_FILE_SIZE = 20 * 1024 * 1024
MAX_PAGES = 12
MAX_TEXT_LENGTH = 80_000
SUPPORTED_EXTENSIONS = {".pdf", ".jpg", ".jpeg", ".png", ".txt"}
_CUIT_IN_TEXT = re.compile(
    r"(?im)\bC[.\s]*U[.\s]*[I1L][.\s]*T"
    r"(?:[ \t]+(?:del?[ \t]+)?(?:emisor|proveedor|receptor|cliente))?"
    r"[.\s:#-]*([0-9]{2}-[0-9]{8}-[0-9]|[0-9]{11})(?![0-9])"
)
_DASHED_CUIT = re.compile(r"(?<![0-9])([0-9]{2}-[0-9]{8}-[0-9])(?![0-9])")
_INVOICE_TEXT = re.compile(r"\b(?:factura|comprobante|importe\s+total|cuit)\b", re.IGNORECASE)


class DocumentReadError(Exception):
    """A safe, actionable message about a local document."""

    def __init__(self, message: str, code: str = "document_unreadable"):
        super().__init__(message)
        self.code = code


def detected_cuits(text: str) -> list[str]:
    matches = [*_CUIT_IN_TEXT.findall(text), *_DASHED_CUIT.findall(text)]
    return list(dict.fromkeys(cuit for value in matches if (cuit := normalize_cuit(value))))


def read_document(upload: FileStorage) -> tuple[str, str]:
    extension = Path(upload.filename or "").suffix.lower()
    if extension not in SUPPORTED_EXTENSIONS:
        raise DocumentReadError("Elegí un archivo PDF, PNG, JPG o TXT.", "unsupported_file")

    with TemporaryDirectory(prefix="fex-document-") as folder:
        document = Path(folder) / f"invoice{extension}"
        upload.save(document)
        size = document.stat().st_size
        if not size or size > MAX_FILE_SIZE:
            raise DocumentReadError("El archivo está vacío o supera los 20 MB.", "file_size_invalid")

        if extension == ".pdf":
            text, method = _read_pdf(document)
        elif extension == ".txt":
            contents = document.read_bytes()
            try:
                text = contents.decode("utf-8-sig")
            except UnicodeDecodeError:
                text = contents.decode("cp1252", errors="replace")
            method = "TXT"
        else:
            text, method = _read_image(document), "OCR de Windows"

    text = text.strip()
    if not text or "\0" in text:
        raise DocumentReadError("No encontré texto legible. Podés pegar el OCR manualmente.", "ocr_empty")
    if len(text) > MAX_TEXT_LENGTH:
        raise DocumentReadError("El texto supera los 80.000 caracteres. Cargá una factura individual.", "ocr_too_large")
    return text, method


def _read_pdf(document: Path) -> tuple[str, str]:
    meta = _run("pdfinfo", [str(document)])
    page_count_match = re.search(r"^Pages:\s+(\d+)", meta, flags=re.MULTILINE)
    if page_count_match is None:
        raise DocumentReadError("No pude determinar cuántas páginas tiene el PDF.")
    page_count = int(page_count_match.group(1))
    if not 1 <= page_count <= MAX_PAGES:
        raise DocumentReadError(f"El PDF debe tener entre 1 y {MAX_PAGES} páginas.", "pdf_page_limit")

    text = _run("pdftotext", ["-layout", "-enc", "UTF-8", str(document), "-"])
    pages = text.split("\f")[:page_count]
    pages += [""] * (page_count - len(pages))
    used_ocr = False
    for page, contents in enumerate(pages, start=1):
        if len(re.findall(r"\w", contents)) >= 30 and _INVOICE_TEXT.search(contents):
            continue
        stem = document.with_name(f"page-{page}")
        page_arg = str(page)
        _run("pdftoppm", ["-f", page_arg, "-l", page_arg, "-r", "170", "-png", "-singlefile", str(document), str(stem)])
        pages[page - 1] = _read_image(stem.with_suffix(".png")) or contents
        used_ocr = True

    return "\n\n".join(pages), "PDF / OCR de Windows" if used_ocr else "Texto del PDF"


def _read_image(document: Path) -> str:
    if os.name != "nt":
        raise DocumentReadError("El OCR local de imágenes requiere Windows. Podés pegar el texto.")
    script = Path(__file__).with_name("ocr_windows.ps1")
    return _run(
        "powershell.exe",
        ["-NoLogo", "-NoProfile", "-NonInteractive", "-File", str(script), "-ImagePath", str(document)],
    )


def _run(program: str, args: list[str]) -> str:
    executable = shutil.which(program)
    if not executable and program in {"pdftoppm", "pdfinfo"}:
        pdftotext = shutil.which("pdftotext")
        if pdftotext:
            neighbor = Path(pdftotext).with_name(program + Path(pdftotext).suffix)
            if neighbor.is_file():
                executable = str(neighbor)
    if not executable:
        raise DocumentReadError(f"No encontré {program} para leer el archivo. Podés pegar el OCR.", "ocr_dependency_missing")

    try:
        result = subprocess.run(
            [executable, *args], stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=45,
            creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
        )
    except (OSError, subprocess.TimeoutExpired):
        raise DocumentReadError("La lectura local tardó demasiado o no pudo iniciarse. Podés pegar el OCR.", "ocr_execution_failed") from None
    if result.returncode:
        raise DocumentReadError("No pude leer el archivo. Revisá que abra correctamente o pegá el OCR.")
    return result.stdout.decode("utf-8", errors="replace")
