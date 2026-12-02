import tempfile
import unittest
from io import BytesIO
from pathlib import Path
from unittest.mock import patch

from fastapi import UploadFile
from fastapi import FastAPI
from fastapi.testclient import TestClient

from api.document_storage import (
    DocumentUploadError,
    resolve_document_path,
    store_document_upload,
)
from api.routes_request import router as requests_router
from api.security import require_staff


class DocumentStorageTests(unittest.IsolatedAsyncioTestCase):
    def test_multipart_endpoint_stores_file_and_metadata(self):
        app = FastAPI()
        app.include_router(requests_router)
        document = {
            "id": 7,
            "request_id": 42,
            "requirement_id": 3,
            "status": "submitted",
            "original_filename": "sample.pdf",
        }

        with tempfile.TemporaryDirectory() as directory:
            with (
                patch("api.document_storage._storage_root", return_value=Path(directory)),
                patch("api.routes_request._authorize_patient_action"),
                patch(
                    "api.routes_request.record_document_submission",
                    return_value=document,
                ) as record,
            ):
                response = TestClient(app).post(
                    "/requests/42/documents",
                    headers={"X-Patient-Token": "synthetic-token"},
                    data={"requirement_id": "3"},
                    files={"file": ("sample.pdf", b"%PDF-1.7 synthetic", "application/pdf")},
                )

                self.assertEqual(response.status_code, 200)
                self.assertEqual(response.json(), {
                    "status": "submitted",
                    "document": document,
                })
                self.assertEqual(record.call_args.args, (42, 3))
                stored = record.call_args.kwargs
                self.assertEqual(stored["original_filename"], "sample.pdf")
                self.assertEqual(stored["mime_type"], "application/pdf")
                self.assertEqual(
                    resolve_document_path(stored["storage_key"]).read_bytes(),
                    b"%PDF-1.7 synthetic",
                )

    def test_failed_database_submission_removes_uploaded_file(self):
        app = FastAPI()
        app.include_router(requests_router)

        with tempfile.TemporaryDirectory() as directory:
            with (
                patch("api.document_storage._storage_root", return_value=Path(directory)),
                patch("api.routes_request._authorize_patient_action"),
                patch(
                    "api.routes_request.record_document_submission",
                    side_effect=ValueError("Document is already waiting for staff review"),
                ),
            ):
                response = TestClient(app).post(
                    "/requests/42/documents",
                    headers={"X-Patient-Token": "synthetic-token"},
                    data={"requirement_id": "3"},
                    files={"file": ("sample.pdf", b"%PDF-1.7 synthetic", "application/pdf")},
                )

            self.assertEqual(response.status_code, 409)
            self.assertEqual(list(Path(directory).rglob("*.pdf")), [])

    def test_staff_file_endpoint_returns_attachment_only_to_authorized_staff(self):
        app = FastAPI()
        app.include_router(requests_router)

        with tempfile.TemporaryDirectory() as directory:
            storage_key = "42/7e3a9c5812294f129c6777b4c8199232.pdf"
            file_path = Path(directory) / "42" / Path(storage_key).name
            file_path.parent.mkdir(parents=True)
            file_path.write_bytes(b"%PDF-1.7 synthetic")
            with (
                patch("api.document_storage._storage_root", return_value=Path(directory)),
                patch(
                    "api.routes_request.get_document_file_metadata",
                    return_value={
                        "storage_key": storage_key,
                        "original_filename": "sample.pdf",
                        "mime_type": "application/pdf",
                    },
                ),
            ):
                unauthorized = TestClient(app).get("/documents/7/file")
                self.assertEqual(unauthorized.status_code, 401)

                app.dependency_overrides[require_staff] = lambda: {
                    "id": 4,
                    "role": "receptionist",
                }
                response = TestClient(app).get("/documents/7/file")

            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.content, b"%PDF-1.7 synthetic")
            self.assertIn("attachment", response.headers["content-disposition"])
            self.assertEqual(response.headers["x-content-type-options"], "nosniff")

    async def test_stores_synthetic_pdf_with_generated_storage_name(self):
        with tempfile.TemporaryDirectory() as directory:
            upload = UploadFile(
                filename="sample.pdf",
                file=BytesIO(b"%PDF-1.7 synthetic test document"),
            )
            with patch("api.document_storage._storage_root", return_value=Path(directory)):
                stored = await store_document_upload(upload, 42)
                path = resolve_document_path(stored["storage_key"])
                self.assertEqual(path.read_bytes(), b"%PDF-1.7 synthetic test document")

        self.assertEqual(stored["original_filename"], "sample.pdf")
        self.assertEqual(stored["mime_type"], "application/pdf")
        self.assertEqual(stored["file_size"], len(b"%PDF-1.7 synthetic test document"))
        self.assertEqual(len(path.stem), 32)

    async def test_rejects_file_content_that_does_not_match_extension(self):
        with tempfile.TemporaryDirectory() as directory:
            upload = UploadFile(filename="sample.png", file=BytesIO(b"%PDF-1.7"))
            with patch("api.document_storage._storage_root", return_value=Path(directory)):
                with self.assertRaises(DocumentUploadError) as error:
                    await store_document_upload(upload, 42)

            self.assertEqual(error.exception.status_code, 400)
            self.assertEqual(list(Path(directory).rglob("*")), [Path(directory) / "42"])
            self.assertEqual(list((Path(directory) / "42").iterdir()), [])

    async def test_rejects_upload_over_configured_size_limit(self):
        with tempfile.TemporaryDirectory() as directory:
            upload = UploadFile(filename="sample.pdf", file=BytesIO(b"%PDF-1"))
            with (
                patch("api.document_storage._storage_root", return_value=Path(directory)),
                patch("api.document_storage.MAX_DOCUMENT_SIZE", 5),
            ):
                with self.assertRaises(DocumentUploadError) as error:
                    await store_document_upload(upload, 42)

            self.assertEqual(error.exception.status_code, 413)

    def test_storage_key_cannot_escape_storage_directory(self):
        with tempfile.TemporaryDirectory() as directory:
            with patch("api.document_storage._storage_root", return_value=Path(directory)):
                with self.assertRaises(ValueError):
                    resolve_document_path("../outside.pdf")


if __name__ == "__main__":
    unittest.main()
