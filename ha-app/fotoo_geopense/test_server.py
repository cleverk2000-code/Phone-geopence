import io
import json
import unittest
from urllib.error import HTTPError, URLError

import server


class Opener:
    def __init__(self, answer):
        self.answer = answer
        self.requests = []

    def open(self, request, timeout):
        self.requests.append((request, timeout))
        if isinstance(self.answer, Exception):
            raise self.answer
        return io.BytesIO(self.answer)


class StatusTests(unittest.TestCase):
    def assert_code(self, code, request):
        with self.assertRaises(server.StatusError) as ctx:
            request()
        self.assertEqual(code, ctx.exception.code)

    def test_real_response_shape_and_outbound_scope(self):
        client = Opener(b'{"changed_states":[],"service_response":{"photos":1,"extra":"never render"}}')
        self.assertEqual(1, server.count_photos("fixture-token", client))
        [(request, timeout)] = client.requests
        self.assertEqual(server.STATUS_ENDPOINT, request.full_url)
        self.assertEqual("POST", request.method)
        self.assertEqual(b"{}", request.data)
        self.assertEqual("Bearer fixture-token", request.get_header("Authorization"))
        self.assertLessEqual(timeout, 4)
        page = server.make_page(1).decode()
        self.assertIn("수신기 정상", page)
        self.assertNotIn("fixture-token", page)
        self.assertNotIn("never render", page)

    def test_distinguishes_missing_token(self):
        client = Opener(b"{}")
        self.assert_code("missing_token", lambda: server.count_photos("", client))
        self.assertEqual(client.requests, [])

    def test_missing_receiver_auth_and_server_errors(self):
        for http, code in [(401,"unauthorized"), (403,"unauthorized"),
                           (404,"not_installed"), (500,"storage"), (503,"storage"),
                           (302,"unexpected")]:
            with self.subTest(http=http):
                response = HTTPError(server.STATUS_ENDPOINT,http,"fixture",{},io.BytesIO(b"secret"))
                self.assert_code(code, lambda: server.count_photos("fixture",Opener(response)))

    def test_unreachable(self):
        self.assert_code("unreachable", lambda: server.count_photos("fixture", Opener(URLError("private"))))
        self.assert_code("unreachable", lambda: server.count_photos("fixture", Opener(TimeoutError("private"))))

    def test_invalid_and_overlong_payloads(self):
        malformed = [b"not-json", b"{}", b"[]" , b"x"*(server.SIZE_LIMIT+1)]
        malformed.extend(json.dumps({"service_response":{"photos":value}}).encode() for value in (True,-1,"1",None,1.2))
        for payload in malformed:
            with self.subTest(payload=payload[:20]):
                self.assert_code("unexpected", lambda: server.count_photos("fixture",Opener(payload)))

    def test_zero_count_is_real_and_error_is_not_faked_as_zero(self):
        self.assertEqual(0, server.count_photos("fixture",Opener(b'{"service_response":{"photos":0}}')))
        self.assertIn("수신기 정상", server.make_page(0).decode())
        self.assertIn("상태 확인 필요", server.make_page(None,"storage").decode())
        self.assertIn("—", server.make_page(None,"storage").decode())


if __name__ == "__main__":
    unittest.main()
