import unittest
from unittest.mock import patch

import httpx

from common.api_client import download_file, request


class APIClientAuthTests(unittest.TestCase):
    def test_staff_token_is_sent_as_bearer_with_server_side_webhook_secret(self):
        response = httpx.Response(
            200,
            json={"status": "ok"},
            request=httpx.Request("GET", "http://testserver/staff/summary"),
        )
        with (
            patch("common.api_client.API_SECRET", "server-secret"),
            patch("common.api_client.httpx.request", return_value=response) as send,
        ):
            result = request(
                "GET",
                "/staff/summary",
                staff_token="opaque-staff-session",
            )

        self.assertEqual(result, {"status": "ok"})
        headers = send.call_args.kwargs["headers"]
        self.assertEqual(headers["X-Webhook-Secret"], "server-secret")
        self.assertEqual(headers["Authorization"], "Bearer opaque-staff-session")

    def test_multipart_upload_sends_form_fields_and_file(self):
        response = httpx.Response(
            201,
            json={"status": "submitted"},
            request=httpx.Request("POST", "http://testserver/requests/41/documents"),
        )
        file_data = ("sample.pdf", b"%PDF-test", "application/pdf")
        with (
            patch("common.api_client.API_SECRET", "server-secret"),
            patch("common.api_client.httpx.request", return_value=response) as send,
        ):
            result = request(
                "POST",
                "/requests/41/documents",
                data={"requirement_id": "3"},
                files={"file": file_data},
                patient_token="patient-token",
            )

        self.assertEqual(result, {"status": "submitted"})
        self.assertEqual(send.call_args.kwargs["data"], {"requirement_id": "3"})
        self.assertEqual(send.call_args.kwargs["files"], {"file": file_data})
        self.assertIsNone(send.call_args.kwargs["json"])
        self.assertEqual(
            send.call_args.kwargs["headers"]["X-Patient-Token"],
            "patient-token",
        )

    def test_staff_file_download_uses_authenticated_request(self):
        response = httpx.Response(
            200,
            content=b"%PDF-test",
            request=httpx.Request("GET", "http://testserver/documents/12/file"),
        )
        with (
            patch("common.api_client.API_SECRET", "server-secret"),
            patch("common.api_client.httpx.get", return_value=response) as send,
        ):
            content = download_file(
                "/documents/12/file",
                staff_token="opaque-staff-session",
            )

        self.assertEqual(content, b"%PDF-test")
        self.assertEqual(
            send.call_args.kwargs["headers"]["Authorization"],
            "Bearer opaque-staff-session",
        )


if __name__ == "__main__":
    unittest.main()
