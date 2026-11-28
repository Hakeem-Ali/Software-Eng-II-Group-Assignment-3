"""Validation and bounded reading for applicant document uploads."""

from __future__ import annotations

import re
import zipfile
from dataclasses import dataclass
from io import BytesIO
from pathlib import PurePath, PureWindowsPath

from fastapi import UploadFile

MAX_ATTACHMENT_BYTES = 5 * 1024 * 1024

_CONTENT_TYPES = {
    ".doc": "application/msword",
    ".docx": "application/vnd.openxmlformats-officedocument.wordprocessingml.document",
    ".pdf": "application/pdf",
    ".txt": "text/plain",
}


class AttachmentValidationError(ValueError):
    """An uploaded application attachment is invalid."""


@dataclass(frozen=True)
class AttachmentUpload:
    filename: str
    content_type: str
    data: bytes


def _safe_filename(filename: str | None) -> str:
    if not filename or "\x00" in filename:
        raise AttachmentValidationError("Choose a file with a valid filename.")
    leaf = PureWindowsPath(filename).name
    leaf = PurePath(leaf).name
    leaf = re.sub(r"[\x00-\x1f\x7f]", "", leaf).strip(" .")
    if not leaf or len(leaf) > 255:
        raise AttachmentValidationError("The filename must be 255 characters or fewer.")
    return leaf


def _validate_content(extension: str, data: bytes) -> None:
    if extension == ".pdf" and not data.startswith(b"%PDF-"):
        raise AttachmentValidationError("The selected file is not a valid PDF.")
    if extension == ".doc" and not data.startswith(bytes.fromhex("D0CF11E0A1B11AE1")):
        raise AttachmentValidationError(
            "The selected file is not a valid Word document."
        )
    if extension == ".docx":
        try:
            with zipfile.ZipFile(BytesIO(data)) as archive:
                names = set(archive.namelist())
        except (OSError, zipfile.BadZipFile):
            names = set()
        if not {"[Content_Types].xml", "word/document.xml"}.issubset(names):
            raise AttachmentValidationError(
                "The selected file is not a valid Word document."
            )
    if extension == ".txt":
        try:
            data.decode("utf-8-sig")
        except UnicodeDecodeError as exc:
            raise AttachmentValidationError(
                "Text files must use UTF-8 encoding."
            ) from exc


async def read_application_attachment(upload: UploadFile) -> AttachmentUpload:
    filename = _safe_filename(upload.filename)
    extension = PurePath(filename).suffix.lower()
    content_type = _CONTENT_TYPES.get(extension)
    if content_type is None:
        raise AttachmentValidationError(
            "Attach a PDF, DOC, DOCX, or UTF-8 TXT file."
        )

    data = await upload.read(MAX_ATTACHMENT_BYTES + 1)
    if not data:
        raise AttachmentValidationError(f"{filename} is empty.")
    if len(data) > MAX_ATTACHMENT_BYTES:
        raise AttachmentValidationError("Each attachment must be 5 MB or smaller.")
    _validate_content(extension, data)
    return AttachmentUpload(filename, content_type, data)
