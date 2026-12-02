import hashlib
import os
from pathlib import Path, PurePosixPath
from uuid import uuid4

from fastapi import UploadFile


MAX_DOCUMENT_SIZE = 10 * 1024 * 1024
_MIME_TYPES = {
    ".pdf": ("application/pdf", b"%PDF-"),
    ".jpg": ("image/jpeg", b"\xff\xd8\xff"),
    ".jpeg": ("image/jpeg", b"\xff\xd8\xff"),
    ".png": ("image/png", b"\x89PNG\r\n\x1a\n"),
}


class DocumentUploadError(ValueError):
    def __init__(self, message: str, status_code: int = 400):
        super().__init__(message)
        self.status_code = status_code


def _storage_root() -> Path:
    configured = os.getenv("CAREFLOW_DOCUMENT_STORAGE")
    default = Path.home() / ".careflow" / "documents"
    return Path(configured).expanduser().resolve() if configured else default.resolve()


def resolve_document_path(storage_key: str) -> Path:
    if "\\" in storage_key:
        raise ValueError("Invalid document storage key")
    key_path = PurePosixPath(storage_key)
    if key_path.is_absolute() or any(part in ("", ".", "..") for part in key_path.parts):
        raise ValueError("Invalid document storage key")

    root = _storage_root()
    path = (root / Path(*key_path.parts)).resolve()
    if root not in path.parents:
        raise ValueError("Invalid document storage key")
    return path


def remove_stored_document(storage_key: str) -> None:
    path = resolve_document_path(storage_key)
    path.unlink(missing_ok=True)


async def store_document_upload(upload: UploadFile, request_id: int) -> dict:
    original_filename = (upload.filename or "").replace("\\", "/").rsplit("/", 1)[-1]
    original_filename = "".join(
        character for character in original_filename if character.isprintable()
    ).strip()
    if not original_filename or len(original_filename) > 255:
        raise DocumentUploadError("Provide a valid filename up to 255 characters")

    extension = Path(original_filename).suffix.lower()
    file_type = _MIME_TYPES.get(extension)
    if file_type is None:
        raise DocumentUploadError("Only PDF, JPG, JPEG, and PNG files are allowed")
    mime_type, signature = file_type

    root = _storage_root()
    request_directory = root / str(request_id)
    request_directory.mkdir(parents=True, exist_ok=True)

    object_name = f"{uuid4().hex}{extension}"
    storage_key = PurePosixPath(str(request_id), object_name).as_posix()
    destination = resolve_document_path(storage_key)
    temporary_path = destination.with_name(f".{uuid4().hex}.upload")
    digest = hashlib.sha256()
    header = bytearray()
    total_size = 0

    try:
        with temporary_path.open("xb") as target:
            while chunk := await upload.read(64 * 1024):
                total_size += len(chunk)
                if total_size > MAX_DOCUMENT_SIZE:
                    raise DocumentUploadError(
                        "Document must be 10 MB or smaller", status_code=413
                    )
                if len(header) < len(signature):
                    header.extend(chunk[: len(signature) - len(header)])
                digest.update(chunk)
                target.write(chunk)

        if total_size == 0:
            raise DocumentUploadError("The uploaded document is empty")
        if not bytes(header).startswith(signature):
            raise DocumentUploadError("The file contents do not match the selected file type")

        os.replace(temporary_path, destination)
    except Exception:
        temporary_path.unlink(missing_ok=True)
        raise

    return {
        "storage_key": storage_key,
        "original_filename": original_filename,
        "mime_type": mime_type,
        "file_size": total_size,
        "sha256": digest.hexdigest(),
    }
