import unittest
from unittest.mock import patch

import httpx

from common.api_client import request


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


if __name__ == "__main__":
    unittest.main()
