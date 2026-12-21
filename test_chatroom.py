"""Security, authorization, and functional tests for the chatroom server."""

import http.cookiejar
from http.server import ThreadingHTTPServer
import json
import threading
import unittest
from unittest.mock import patch
import urllib.error
import urllib.parse
import urllib.request

import server
from server import ChatHandler, ChatHub


def make_client(port: int):
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))

    def req(method: str, path: str, payload=None):
        data = json.dumps(payload).encode() if payload is not None else None
        headers = {"Content-Type": "application/json"} if data else {}
        r = urllib.request.Request(
            f"http://127.0.0.1:{port}{path}", data=data, headers=headers, method=method
        )
        with opener.open(r) as resp:
            return json.loads(resp.read().decode())

    return req


class ChatroomSecurityTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        ChatHandler.hub = ChatHub(store_path=None)
        cls.server = ThreadingHTTPServer(("127.0.0.1", 0), ChatHandler)
        cls.port = cls.server.server_address[1]
        cls.thread = threading.Thread(target=cls.server.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls) -> None:
        cls.server.shutdown()
        cls.server.server_close()

    def test_auth_idor_delete_and_bruteforce_protection(self) -> None:
        anon = make_client(self.port)
        alice = make_client(self.port)
        bob = make_client(self.port)

        # 1. Unauthenticated access rejected (401)
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            anon("GET", "/api/rooms")
        self.assertEqual(ctx.exception.code, 401)

        # 2. Register Alice & Bob with HttpOnly session cookies
        alice("POST", "/api/auth/register", {"name": "Alice", "password": "password123"})
        bob("POST", "/api/auth/register", {"name": "Bob", "password": "password123"})

        # 3. Brute-force lockout after 5 wrong passwords (429)
        for _ in range(5):
            with self.assertRaises(urllib.error.HTTPError) as err:
                anon("POST", "/api/auth/login", {"name": "Alice", "password": "wrongpass"})
            self.assertEqual(err.exception.code, 401)
        with self.assertRaises(urllib.error.HTTPError) as locked:
            anon("POST", "/api/auth/login", {"name": "Alice", "password": "wrongpass"})
        self.assertEqual(locked.exception.code, 429)

        # 4. Private room IDOR check: Bob cannot read Alice's private room
        room = alice("POST", "/api/rooms", {"name": "Secret"})["room"]
        with self.assertRaises(urllib.error.HTTPError) as forb:
            bob("GET", f"/api/messages?room_id={room['id']}")
        self.assertEqual(forb.exception.code, 403)

        # 5. Message deletion authorization: Bob cannot delete Alice's lobby message
        msg = alice("POST", "/api/messages", {"room_id": "lobby", "text": "Hello!"})["message"]
        with self.assertRaises(urllib.error.HTTPError) as del_forb:
            bob("DELETE", f"/api/messages?room_id=lobby&id={msg['id']}")
        self.assertEqual(del_forb.exception.code, 403)

        # Alice can delete her own message
        self.assertTrue(alice("DELETE", f"/api/messages?room_id=lobby&id={msg['id']}")["deleted"])

        # 6. Online users list includes active users and removes logged-out users
        rooms_data = alice("GET", "/api/rooms")
        self.assertIn("online_users", rooms_data)
        self.assertIn("Alice", rooms_data["online_users"])
        bob("GET", "/api/rooms")
        rooms_data2 = alice("GET", "/api/rooms")
        self.assertIn("Bob", rooms_data2["online_users"])
        bob("POST", "/api/auth/logout", {})
        rooms_data3 = alice("GET", "/api/rooms")
        self.assertNotIn("Bob", rooms_data3["online_users"])

    def test_google_login_flow(self) -> None:
        g_client = make_client(self.port)

        # 1. Without GOOGLE_CLIENT_ID configured, /api/auth/google returns 503
        with patch.object(server, "GOOGLE_CLIENT_ID", ""):
            me = g_client("GET", "/api/auth/me")
            self.assertFalse(me["google_enabled"])
            with self.assertRaises(urllib.error.HTTPError) as unavail:
                g_client("POST", "/api/auth/google", {"credential": "tok"})
            self.assertEqual(unavail.exception.code, 503)

        # 2. With GOOGLE_CLIENT_ID and verified token
        fake_info = {"sub": "sub-12345", "email": "wade@gmail.com", "name": "Wade"}
        with patch.object(server, "GOOGLE_CLIENT_ID", "test-client-id"), patch.object(
            server, "verify_google_id_token", return_value=fake_info
        ):
            me = g_client("GET", "/api/auth/me")
            self.assertTrue(me["google_enabled"])
            self.assertEqual(me["google_client_id"], "test-client-id")

            # First login asks for unique display name
            step1 = g_client("POST", "/api/auth/google", {"credential": "tok"})
            self.assertFalse(step1["ok"])
            self.assertTrue(step1["needs_name"])
            self.assertEqual(step1["suggested_name"], "Wade")

            # Duplicate name ("Alice" already exists) rejected with 409
            with self.assertRaises(urllib.error.HTTPError) as dup:
                g_client("POST", "/api/auth/google", {"credential": "tok", "name": "Alice"})
            self.assertEqual(dup.exception.code, 409)

            # Unique name succeeds and sets session cookie
            step2 = g_client("POST", "/api/auth/google", {"credential": "tok", "name": "WadeGmail"})
            self.assertTrue(step2["ok"])
            self.assertEqual(step2["name"], "WadeGmail")
            self.assertEqual(g_client("GET", "/api/auth/me")["name"], "WadeGmail")

            # Password login on Google-linked account must be rejected (401)
            with self.assertRaises(urllib.error.HTTPError) as bad_pw:
                g_client("POST", "/api/auth/login", {"name": "WadeGmail", "password": "password123"})
            self.assertEqual(bad_pw.exception.code, 401)


if __name__ == "__main__":
    unittest.main()
