#!/usr/bin/env python3
"""Lightweight real-time multi-room chatroom server with session auth & ACLs."""

from datetime import datetime
import hashlib
import hmac
from http import HTTPStatus
from http.cookies import SimpleCookie
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
import json
import mimetypes
import os
from pathlib import Path
import queue
import secrets
import threading
import time
from typing import Any, Callable, Dict, List, Optional
from urllib.error import URLError
from urllib.parse import parse_qs, quote, urlparse
from urllib.request import urlopen
import uuid

ROOT_DIR = Path(__file__).resolve().parent
WEB_DIR = ROOT_DIR / "web"
DATA_FILE = ROOT_DIR / "data" / "store.json"

LOBBY_ID = "lobby"
SESSION_COOKIE = "chat_sid"
SESSION_TTL_SEC = 86400 * 7
MAX_LOGIN_FAILS = 5
LOCKOUT_SEC = 60
GOOGLE_CLIENT_ID = os.environ.get("GOOGLE_CLIENT_ID", "").strip()


def hash_password(password: str, salt_hex: Optional[str] = None) -> Dict[str, str]:
    salt = bytes.fromhex(salt_hex) if salt_hex else secrets.token_bytes(16)
    dk = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 200_000)
    return {"salt": salt.hex(), "hash": dk.hex()}


def verify_password(password: str, stored: Dict[str, str]) -> bool:
    if "salt" not in stored or "hash" not in stored:
        return False
    check = hash_password(password, stored["salt"])
    return hmac.compare_digest(check["hash"], stored["hash"])


def verify_google_id_token(id_token: str, expected_client_id: str) -> Optional[Dict[str, str]]:
    """Verify a Google Identity Services ID token via Google's tokeninfo endpoint."""
    if not id_token or not expected_client_id:
        return None
    url = f"https://oauth2.googleapis.com/tokeninfo?id_token={quote(id_token, safe='')}"
    try:
        with urlopen(url, timeout=6) as resp:
            if resp.status != 200:
                return None
            info = json.loads(resp.read().decode("utf-8"))
    except (URLError, TimeoutError, ValueError, OSError):
        return None

    if info.get("aud") != expected_client_id:
        return None
    if info.get("iss") not in ("accounts.google.com", "https://accounts.google.com"):
        return None
    if str(info.get("email_verified", "")).lower() != "true":
        return None
    try:
        if int(info.get("exp", 0)) <= int(time.time()):
            return None
    except (TypeError, ValueError):
        return None

    sub = str(info.get("sub", "")).strip()
    email = str(info.get("email", "")).strip()
    if not sub or not email:
        return None
    return {
        "sub": sub,
        "email": email,
        "name": str(info.get("name", "")).strip(),
    }


class ChatHub:
    """Thread-safe persistent user, session, room (by unique ID), and SSE hub."""

    def __init__(self, store_path: Optional[Path] = DATA_FILE) -> None:
        self._lock = threading.Lock()
        self._store_path = store_path
        self._users: Dict[str, Dict[str, str]] = {}
        self._google_users: Dict[str, Dict[str, str]] = {}
        self._sessions: Dict[str, Dict[str, Any]] = {}
        self._login_failures: Dict[str, List[float]] = {}
        self._rooms: Dict[str, Dict[str, Any]] = {}
        self._messages: Dict[str, List[Dict[str, Any]]] = {}
        self._pending_invites: Dict[str, Dict[str, str]] = {}
        self._subscribers: Dict[str, List[queue.Queue]] = {}
        self._online_counts: Dict[str, int] = {}
        self._last_seen: Dict[str, float] = {}
        self._load_store()
        if LOBBY_ID not in self._rooms:
            self._rooms[LOBBY_ID] = {
                "id": LOBBY_ID,
                "name": "大廳",
                "is_private": False,
                "admin": None,
                "members": [],
            }
            self._messages[LOBBY_ID] = [
                {
                    "id": str(uuid.uuid4()),
                    "room_id": LOBBY_ID,
                    "sender": "系統小助手",
                    "text": "歡迎來到即時聊天室！",
                    "time": datetime.now().strftime("%H:%M"),
                    "system": True,
                    "read_by": [],
                    "reply_to": None,
                }
            ]
            self._save_store()

    def _load_store(self) -> None:
        if not self._store_path or not self._store_path.is_file():
            return
        try:
            data = json.loads(self._store_path.read_text(encoding="utf-8"))
            self._users = data.get("users", {})
            self._google_users = data.get("google_users", {})
            self._rooms = data.get("rooms", {})
            self._messages = data.get("messages", {})
            self._pending_invites = data.get("pending_invites", {})
        except Exception:  # noqa: BLE001
            pass

    def _save_store(self) -> None:
        if not self._store_path:
            return
        self._store_path.parent.mkdir(parents=True, exist_ok=True)
        payload = {
            "users": self._users,
            "google_users": self._google_users,
            "rooms": self._rooms,
            "messages": {k: v[-200:] for k, v in self._messages.items()},
            "pending_invites": self._pending_invites,
        }
        self._store_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        try:
            os.chmod(self._store_path, 0o600)
        except OSError:
            pass

    def _broadcast(self, room_id: str, event: Dict[str, Any]) -> None:
        for q in list(self._subscribers.get(room_id, [])):
            try:
                q.put_nowait(event)
            except queue.Full:
                pass

    def _issue_session(self, name: str) -> str:
        token = secrets.token_urlsafe(32)
        self._sessions[token] = {"user": name, "exp": time.time() + SESSION_TTL_SEC}
        return token

    def get_session_user(self, token: str) -> Optional[str]:
        if not token:
            return None
        with self._lock:
            sess = self._sessions.get(token)
            if not sess:
                return None
            if sess["exp"] < time.time():
                del self._sessions[token]
                return None
            return sess["user"]

    def revoke_session(self, token: str) -> None:
        if not token:
            return
        with self._lock:
            sess = self._sessions.pop(token, None)
            if sess:
                user = sess.get("user")
                if user and not any(s.get("user") == user for s in self._sessions.values()):
                    self._online_counts.pop(user, None)
                    self._last_seen.pop(user, None)
                    self._broadcast_presence_locked()

    def register_account(self, name: str, password: str) -> Dict[str, Any]:
        clean = name.strip()[:24]
        if not clean:
            return {"ok": False, "status": HTTPStatus.BAD_REQUEST, "error": "請輸入名稱"}
        if len(password) < 8:
            return {
                "ok": False,
                "status": HTTPStatus.BAD_REQUEST,
                "error": "密碼長度至少需要 8 個字元",
            }
        with self._lock:
            if clean in self._users:
                return {
                    "ok": False,
                    "status": HTTPStatus.CONFLICT,
                    "error": f"「{clean}」已經有人使用了，請換一個其他名稱或切換到登入",
                }
            self._users[clean] = hash_password(password)
            token = self._issue_session(clean)
            self._save_store()
            return {"ok": True, "name": clean, "token": token}

    def login_account(self, name: str, password: str, client_ip: str = "") -> Dict[str, Any]:
        clean = name.strip()[:24]
        if not clean or not password:
            return {"ok": False, "status": HTTPStatus.BAD_REQUEST, "error": "請輸入名稱與密碼"}
        now = time.time()
        rl_key = f"{client_ip}:{clean}"
        with self._lock:
            recent = [t for t in self._login_failures.get(rl_key, []) if now - t < LOCKOUT_SEC]
            self._login_failures[rl_key] = recent
            if len(recent) >= MAX_LOGIN_FAILS:
                return {
                    "ok": False,
                    "status": HTTPStatus.TOO_MANY_REQUESTS,
                    "error": "密碼錯誤次數過多，請 1 分鐘後再試",
                }

            stored = self._users.get(clean)
            if not stored or not verify_password(password, stored):
                recent.append(now)
                self._login_failures[rl_key] = recent
                return {
                    "ok": False,
                    "status": HTTPStatus.UNAUTHORIZED,
                    "error": "名稱或密碼錯誤",
                }
            self._login_failures.pop(rl_key, None)
            token = self._issue_session(clean)
            return {"ok": True, "name": clean, "token": token}

    def login_with_google(
        self,
        id_token: str,
        preferred_name: str = "",
        client_id: Optional[str] = None,
        verifier: Optional[Callable[[str, str], Optional[Dict[str, str]]]] = None,
    ) -> Dict[str, Any]:
        cid = GOOGLE_CLIENT_ID if client_id is None else client_id
        if not cid:
            return {
                "ok": False,
                "status": HTTPStatus.SERVICE_UNAVAILABLE,
                "error": "尚未設定 GOOGLE_CLIENT_ID，請先於伺服器環境變數設定 Google OAuth Client ID",
            }
        if not id_token:
            return {"ok": False, "status": HTTPStatus.BAD_REQUEST, "error": "缺少 Google 登入憑證"}
        verify_fn = verifier or verify_google_id_token
        info = verify_fn(id_token, cid)
        if not info:
            return {
                "ok": False,
                "status": HTTPStatus.UNAUTHORIZED,
                "error": "Google 登入驗證失敗或憑證已過期，請重新登入",
            }

        sub = info["sub"]
        email = info["email"]
        with self._lock:
            existing = self._google_users.get(sub)
            if existing:
                name = existing["name"]
                token = self._issue_session(name)
                return {"ok": True, "name": name, "email": email, "token": token}

            clean = preferred_name.strip()[:24]
            if not clean:
                suggested = (info.get("name") or email.split("@")[0]).strip()[:24]
                return {
                    "ok": False,
                    "status": HTTPStatus.OK,
                    "needs_name": True,
                    "suggested_name": suggested,
                    "email": email,
                }
            if clean in self._users:
                return {
                    "ok": False,
                    "status": HTTPStatus.CONFLICT,
                    "needs_name": True,
                    "error": f"「{clean}」已經有人使用了，請換一個其他名稱",
                }
            self._users[clean] = {"auth_type": "google", "google_sub": sub, "email": email}
            self._google_users[sub] = {"name": clean, "email": email}
            token = self._issue_session(clean)
            self._save_store()
            return {"ok": True, "name": clean, "email": email, "token": token}

    def can_access_room(self, room_id: str, user: str) -> bool:
        with self._lock:
            info = self._rooms.get(room_id)
            if not info:
                return False
            if not info["is_private"]:
                return True
            return bool(user and user in info["members"])

    def get_rooms_for_user(self, user: str) -> List[Dict[str, Any]]:
        with self._lock:
            result = []
            for rid, info in self._rooms.items():
                if not info["is_private"] or (user and user in info["members"]):
                    msgs = self._messages.get(rid, [])
                    unread = sum(
                        1
                        for m in msgs
                        if not m.get("system")
                        and m.get("sender") != user
                        and user not in m.get("read_by", [])
                    )
                    result.append(
                        {
                            "id": rid,
                            "name": info["name"],
                            "is_private": info["is_private"],
                            "admin": info["admin"],
                            "members": list(info["members"]),
                            "unread_count": unread,
                        }
                    )
            return result

    def get_invites_for_user(self, user: str) -> List[Dict[str, str]]:
        with self._lock:
            inv_map = self._pending_invites.get(user, {})
            out = []
            for rid, inviter in inv_map.items():
                if rid in self._rooms:
                    out.append(
                        {"room_id": rid, "room_name": self._rooms[rid]["name"], "from": inviter}
                    )
            return out

    def create_room(self, name: str, creator: str) -> Dict[str, Any]:
        clean_name = name.strip()[:24]
        if not clean_name:
            raise ValueError("Room name is required")
        rid = f"grp_{uuid.uuid4().hex[:10]}"
        with self._lock:
            self._rooms[rid] = {
                "id": rid,
                "name": clean_name,
                "is_private": True,
                "admin": creator,
                "members": [creator],
            }
            self._messages[rid] = [
                {
                    "id": str(uuid.uuid4()),
                    "room_id": rid,
                    "sender": "系統小助手",
                    "text": f"歡迎來到「{clean_name}」！管理員為「{creator}」。",
                    "time": datetime.now().strftime("%H:%M"),
                    "system": True,
                    "read_by": [],
                    "reply_to": None,
                }
            ]
            self._subscribers.setdefault(rid, [])
            self._save_store()
            return dict(self._rooms[rid])

    def add_member(self, room_id: str, actor: str, member_name: str) -> Dict[str, Any]:
        clean_member = member_name.strip()[:24]
        with self._lock:
            info = self._rooms.get(room_id)
            if not info:
                return {"ok": False, "error": "群組不存在"}
            if not info["is_private"]:
                return {"ok": False, "error": "公開頻道無需邀請"}
            if info["admin"] != actor:
                return {"ok": False, "error": "只有群組管理員可以邀請成員"}
            if clean_member not in self._users:
                return {"ok": False, "error": f"找不到「{clean_member}」，請確認對方已註冊"}
            if clean_member in info["members"]:
                return {"ok": True, "members": list(info["members"]), "already": True}
            self._pending_invites.setdefault(clean_member, {})[room_id] = actor
            self._save_store()
            return {"ok": True, "invited": True, "members": list(info["members"])}

    def respond_invite(self, room_id: str, user: str, accept: bool) -> Dict[str, Any]:
        with self._lock:
            inv_map = self._pending_invites.get(user, {})
            if room_id not in inv_map:
                return {"ok": False, "error": "邀請不存在或已處理"}
            inviter = inv_map.pop(room_id)
            info = self._rooms.get(room_id)
            if not accept:
                self._save_store()
                return {"ok": True, "accepted": False}
            if not info:
                self._save_store()
                return {"ok": False, "error": "群組已不存在"}
            if user not in info["members"]:
                info["members"].append(user)
            sys_msg = {
                "id": str(uuid.uuid4()),
                "room_id": room_id,
                "sender": "系統小助手",
                "text": f"「{user}」已同意「{inviter}」的邀請加入群組。",
                "time": datetime.now().strftime("%H:%M"),
                "system": True,
                "read_by": [],
                "reply_to": None,
            }
            self._messages.setdefault(room_id, []).append(sys_msg)
            self._save_store()
            self._broadcast(room_id, {"type": "message", "message": sys_msg})
            self._broadcast(
                room_id,
                {"type": "members_updated", "members": list(info["members"]), "admin": info["admin"]},
            )
            return {"ok": True, "accepted": True, "members": list(info["members"])}

    def kick_member(self, room_id: str, actor: str, member_name: str) -> Dict[str, Any]:
        with self._lock:
            info = self._rooms.get(room_id)
            if not info:
                return {"ok": False, "error": "群組不存在"}
            if not info["is_private"]:
                return {"ok": False, "error": "公開頻道無法踢人"}
            if info["admin"] != actor:
                return {"ok": False, "error": "只有群組管理員可以踢除成員"}
            if member_name == actor:
                return {"ok": False, "error": "無法踢除自己"}
            if member_name not in info["members"]:
                return {"ok": False, "error": "該用戶不在群組內"}
            info["members"] = [m for m in info["members"] if m != member_name]
            sys_msg = {
                "id": str(uuid.uuid4()),
                "room_id": room_id,
                "sender": "系統小助手",
                "text": f"「{member_name}」已被管理員移出群組。",
                "time": datetime.now().strftime("%H:%M"),
                "system": True,
                "read_by": [],
                "reply_to": None,
            }
            self._messages.setdefault(room_id, []).append(sys_msg)
            self._save_store()
            self._broadcast(room_id, {"type": "message", "message": sys_msg})
            self._broadcast(
                room_id,
                {
                    "type": "members_updated",
                    "members": list(info["members"]),
                    "admin": info["admin"],
                    "kicked": member_name,
                },
            )
            return {"ok": True, "members": list(info["members"])}

    def transfer_admin(self, room_id: str, actor: str, target: str) -> Dict[str, Any]:
        with self._lock:
            info = self._rooms.get(room_id)
            if not info:
                return {"ok": False, "error": "群組不存在"}
            if not info["is_private"]:
                return {"ok": False, "error": "公開頻道無管理員"}
            if info["admin"] != actor:
                return {"ok": False, "error": "只有現任管理員可以轉交權限"}
            if target not in info["members"]:
                return {"ok": False, "error": "對方必須先是群組成員"}
            info["admin"] = target
            sys_msg = {
                "id": str(uuid.uuid4()),
                "room_id": room_id,
                "sender": "系統小助手",
                "text": f"管理員權限已由「{actor}」轉交給「{target}」。",
                "time": datetime.now().strftime("%H:%M"),
                "system": True,
                "read_by": [],
                "reply_to": None,
            }
            self._messages.setdefault(room_id, []).append(sys_msg)
            self._save_store()
            self._broadcast(room_id, {"type": "message", "message": sys_msg})
            self._broadcast(
                room_id,
                {"type": "members_updated", "members": list(info["members"]), "admin": target},
            )
            return {"ok": True, "admin": target}

    def leave_room(self, room_id: str, user: str) -> Dict[str, Any]:
        with self._lock:
            info = self._rooms.get(room_id)
            if not info:
                return {"ok": False, "error": "群組不存在"}
            if not info["is_private"]:
                return {"ok": False, "error": "無法退出公開頻道"}
            if user not in info["members"]:
                return {"ok": False, "error": "你不在這個群組內"}
            info["members"] = [m for m in info["members"] if m != user]
            if not info["members"]:
                del self._rooms[room_id]
                self._messages.pop(room_id, None)
                self._subscribers.pop(room_id, None)
                self._save_store()
                return {"ok": True, "deleted": True}
            if info["admin"] == user:
                info["admin"] = info["members"][0]
            sys_msg = {
                "id": str(uuid.uuid4()),
                "room_id": room_id,
                "sender": "系統小助手",
                "text": f"「{user}」已退出群組。",
                "time": datetime.now().strftime("%H:%M"),
                "system": True,
                "read_by": [],
                "reply_to": None,
            }
            self._messages.setdefault(room_id, []).append(sys_msg)
            self._save_store()
            self._broadcast(room_id, {"type": "message", "message": sys_msg})
            self._broadcast(
                room_id,
                {"type": "members_updated", "members": list(info["members"]), "admin": info["admin"]},
            )
            return {"ok": True, "members": list(info["members"])}

    def delete_room(self, room_id: str, actor: str) -> Dict[str, Any]:
        if room_id == LOBBY_ID:
            return {"ok": False, "error": "大廳無法刪除"}
        with self._lock:
            info = self._rooms.get(room_id)
            if not info:
                return {"ok": False, "error": "群組不存在"}
            if info["admin"] != actor:
                return {"ok": False, "error": "只有管理員可以刪除群組"}
            del self._rooms[room_id]
            self._messages.pop(room_id, None)
            self._subscribers.pop(room_id, None)
            self._save_store()
            return {"ok": True}

    def get_history(self, room_id: str) -> List[Dict[str, Any]]:
        with self._lock:
            return [
                dict(m, read_by=list(m.get("read_by", [])))
                for m in self._messages.get(room_id, [])[-100:]
            ]

    def touch_online(self, user: str) -> None:
        if not user:
            return
        with self._lock:
            self._last_seen[user] = time.time()

    def get_online_users(self) -> List[str]:
        now = time.time()
        with self._lock:
            stale = [u for u, ts in self._last_seen.items() if now - ts > 10]
            for u in stale:
                self._last_seen.pop(u, None)
            return sorted(set(self._online_counts.keys()) | set(self._last_seen.keys()))

    def _broadcast_presence_locked(self) -> None:
        now = time.time()
        stale = [u for u, ts in self._last_seen.items() if now - ts > 10]
        for u in stale:
            self._last_seen.pop(u, None)
        online = sorted(set(self._online_counts.keys()) | set(self._last_seen.keys()))
        evt = {"type": "presence", "online_users": online}
        for subs in self._subscribers.values():
            for q in list(subs):
                try:
                    q.put_nowait(evt)
                except queue.Full:
                    pass

    def subscribe(self, room_id: str, user: Optional[str] = None) -> queue.Queue:
        q: queue.Queue = queue.Queue(maxsize=100)
        with self._lock:
            self._subscribers.setdefault(room_id, []).append(q)
            if user:
                prev = self._online_counts.get(user, 0)
                self._online_counts[user] = prev + 1
                self._last_seen[user] = time.time()
                if prev == 0:
                    self._broadcast_presence_locked()
        return q

    def unsubscribe(self, room_id: str, q: queue.Queue, user: Optional[str] = None) -> None:
        with self._lock:
            subs = self._subscribers.get(room_id, [])
            if q in subs:
                subs.remove(q)
            if user and user in self._online_counts:
                nxt = self._online_counts[user] - 1
                if nxt <= 0:
                    self._online_counts.pop(user, None)
                    self._last_seen.pop(user, None)
                    self._broadcast_presence_locked()
                else:
                    self._online_counts[user] = nxt

    def publish(
        self,
        room_id: str,
        sender: str,
        text: str,
        reply_to: Optional[Dict[str, str]] = None,
    ) -> Dict[str, Any]:
        clean_reply = None
        if isinstance(reply_to, dict) and reply_to.get("text"):
            clean_reply = {
                "id": str(reply_to.get("id", "")),
                "sender": str(reply_to.get("sender", ""))[:24],
                "text": str(reply_to.get("text", ""))[:120],
            }
        msg = {
            "id": str(uuid.uuid4()),
            "room_id": room_id,
            "sender": sender,
            "text": text,
            "time": datetime.now().strftime("%H:%M"),
            "system": False,
            "read_by": [],
            "reply_to": clean_reply,
        }
        with self._lock:
            self._messages.setdefault(room_id, []).append(msg)
            if len(self._messages[room_id]) > 200:
                self._messages[room_id] = self._messages[room_id][-200:]
            self._save_store()
            self._broadcast(room_id, {"type": "message", "message": msg})
        return msg

    def delete_message(self, room_id: str, msg_id: str, actor: str) -> Dict[str, Any]:
        with self._lock:
            info = self._rooms.get(room_id)
            if not info:
                return {"ok": False, "status": HTTPStatus.NOT_FOUND, "error": "群組不存在"}
            msgs = self._messages.get(room_id, [])
            target = next((m for m in msgs if m.get("id") == msg_id), None)
            if not target:
                return {"ok": False, "status": HTTPStatus.NOT_FOUND, "error": "訊息不存在"}
            if target.get("system"):
                return {"ok": False, "status": HTTPStatus.FORBIDDEN, "error": "無法刪除系統訊息"}
            is_sender = target.get("sender") == actor
            is_admin = info.get("admin") == actor
            if not (is_sender or is_admin):
                return {
                    "ok": False,
                    "status": HTTPStatus.FORBIDDEN,
                    "error": "只能刪除自己發送的訊息",
                }
            self._messages[room_id] = [m for m in msgs if m.get("id") != msg_id]
            self._save_store()
            self._broadcast(room_id, {"type": "delete_message", "id": msg_id})
            return {"ok": True, "status": HTTPStatus.OK}

    def mark_read(self, room_id: str, reader: str) -> List[str]:
        updated_ids: List[str] = []
        with self._lock:
            for m in self._messages.get(room_id, []):
                if m.get("system") or m.get("sender") == reader:
                    continue
                readers = m.setdefault("read_by", [])
                if reader not in readers:
                    readers.append(reader)
                    updated_ids.append(m["id"])
            if updated_ids:
                self._save_store()
                self._broadcast(
                    room_id,
                    {"type": "read_receipt", "reader": reader, "ids": updated_ids},
                )
        return updated_ids


HUB = ChatHub()


class ChatHandler(SimpleHTTPRequestHandler):
    """Serve static frontend assets, authenticated REST endpoints, and SSE stream."""

    hub = HUB

    def end_headers(self) -> None:
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "strict-origin-when-cross-origin")
        self.send_header("Cross-Origin-Opener-Policy", "same-origin-allow-popups")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; "
            "script-src 'self' https://accounts.google.com; "
            "style-src 'self' 'unsafe-inline' https://accounts.google.com; "
            "connect-src 'self' https://accounts.google.com; "
            "frame-src 'self' https://accounts.google.com; "
            "img-src 'self' data: https://*.googleusercontent.com https://accounts.google.com",
        )
        super().end_headers()

    def translate_path(self, path: str) -> str:
        clean = path.split("?", 1)[0].split("#", 1)[0]
        if clean == "/":
            clean = "/index.html"
        rel = clean.lstrip("/")
        candidate = (WEB_DIR / rel).resolve()
        if WEB_DIR.resolve() not in candidate.parents and candidate != WEB_DIR.resolve():
            return str(WEB_DIR / "index.html")
        return str(candidate)

    def guess_type(self, path: str) -> str:
        ctype, _ = mimetypes.guess_type(path)
        return ctype or "application/octet-stream"

    def _get_session_token(self) -> str:
        raw_cookie = self.headers.get("Cookie", "")
        if not raw_cookie:
            return ""
        cookie = SimpleCookie()
        cookie.load(raw_cookie)
        return cookie[SESSION_COOKIE].value if SESSION_COOKIE in cookie else ""

    def _current_user(self) -> Optional[str]:
        return self.hub.get_session_user(self._get_session_token())

    def _send_json(
        self, status: int, data: Any, set_cookie: Optional[str] = None
    ) -> None:
        body = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        if set_cookie is not None:
            self.send_header("Set-Cookie", set_cookie)
        self.end_headers()
        self.wfile.write(body)

    def _require_auth(self) -> Optional[str]:
        user = self._current_user()
        if not user:
            self._send_json(HTTPStatus.UNAUTHORIZED, {"error": "請先登入"})
            return None
        return user

    def do_GET(self) -> None:
        parsed = urlparse(self.path)
        qs = parse_qs(parsed.query)
        if parsed.path == "/api/auth/me":
            user = self._current_user()
            self._send_json(
                HTTPStatus.OK,
                {
                    "authenticated": bool(user),
                    "name": user,
                    "google_enabled": bool(GOOGLE_CLIENT_ID),
                    "google_client_id": GOOGLE_CLIENT_ID,
                },
            )
            return

        if parsed.path == "/api/rooms":
            user = self._require_auth()
            if not user:
                return
            self.hub.touch_online(user)
            self._send_json(
                HTTPStatus.OK,
                {
                    "rooms": self.hub.get_rooms_for_user(user),
                    "invites": self.hub.get_invites_for_user(user),
                    "online_users": self.hub.get_online_users(),
                },
            )
            return

        if parsed.path == "/api/messages":
            user = self._require_auth()
            if not user:
                return
            room_id = (qs.get("room_id", [LOBBY_ID])[0] or LOBBY_ID).strip()
            if not self.hub.can_access_room(room_id, user):
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "無權存取此群組"})
                return
            self._send_json(HTTPStatus.OK, {"messages": self.hub.get_history(room_id)})
            return

        if parsed.path == "/api/stream":
            user = self._require_auth()
            if not user:
                return
            room_id = (qs.get("room_id", [LOBBY_ID])[0] or LOBBY_ID).strip()
            if not self.hub.can_access_room(room_id, user):
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "無權存取此群組"})
                return
            self._handle_sse(room_id, user=user)
            return

        super().do_GET()

    def _handle_sse(self, room_id: str, user: Optional[str] = None) -> None:
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self.end_headers()

        q = self.hub.subscribe(room_id, user=user)
        try:
            self.wfile.write(b": connected\n\n")
            self.wfile.flush()
            while True:
                try:
                    evt = q.get(timeout=15)
                    payload = f"data: {json.dumps(evt, ensure_ascii=False)}\n\n".encode("utf-8")
                    self.wfile.write(payload)
                    self.wfile.flush()
                except queue.Empty:
                    self.wfile.write(b": keepalive\n\n")
                    self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass
        finally:
            self.hub.unsubscribe(room_id, q, user=user)

    def do_POST(self) -> None:
        parsed = urlparse(self.path)
        if parsed.path not in (
            "/api/auth/register",
            "/api/auth/login",
            "/api/auth/google",
            "/api/auth/logout",
            "/api/messages",
            "/api/rooms",
            "/api/rooms/members",
            "/api/rooms/invites/respond",
            "/api/rooms/admin",
            "/api/rooms/leave",
            "/api/read",
        ):
            self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
            return

        if parsed.path == "/api/auth/logout":
            self.hub.revoke_session(self._get_session_token())
            self._send_json(
                HTTPStatus.OK,
                {"ok": True},
                set_cookie=f"{SESSION_COOKIE}=; Path=/; HttpOnly; SameSite=Lax; Max-Age=0",
            )
            return

        length = int(self.headers.get("Content-Length", "0"))
        if length <= 0 or length > 64_000:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid body length"})
            return
        try:
            body = json.loads(self.rfile.read(length).decode("utf-8", errors="replace"))
        except json.JSONDecodeError:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Invalid JSON"})
            return

        if parsed.path == "/api/auth/register":
            res = self.hub.register_account(
                str(body.get("name", "")), str(body.get("password", ""))
            )
            if res["ok"]:
                cookie = f"{SESSION_COOKIE}={res.pop('token')}; Path=/; HttpOnly; SameSite=Lax; Max-Age={SESSION_TTL_SEC}"
                self._send_json(HTTPStatus.OK, res, set_cookie=cookie)
            else:
                self._send_json(res["status"], res)
            return

        if parsed.path == "/api/auth/login":
            client_ip = self.client_address[0] if self.client_address else ""
            res = self.hub.login_account(
                str(body.get("name", "")), str(body.get("password", "")), client_ip=client_ip
            )
            if res["ok"]:
                cookie = f"{SESSION_COOKIE}={res.pop('token')}; Path=/; HttpOnly; SameSite=Lax; Max-Age={SESSION_TTL_SEC}"
                self._send_json(HTTPStatus.OK, res, set_cookie=cookie)
            else:
                self._send_json(res["status"], res)
            return

        if parsed.path == "/api/auth/google":
            res = self.hub.login_with_google(
                str(body.get("credential", "")), str(body.get("name", ""))
            )
            if res["ok"]:
                cookie = f"{SESSION_COOKIE}={res.pop('token')}; Path=/; HttpOnly; SameSite=Lax; Max-Age={SESSION_TTL_SEC}"
                self._send_json(HTTPStatus.OK, res, set_cookie=cookie)
            else:
                self._send_json(res["status"], res)
            return

        # All endpoints below require a valid authenticated session
        user = self._require_auth()
        if not user:
            return

        if parsed.path == "/api/rooms":
            name = str(body.get("name", "")).strip()[:24]
            if not name:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Group name is required"})
                return
            room_info = self.hub.create_room(name, user)
            self._send_json(
                HTTPStatus.OK,
                {"room": room_info, "rooms": self.hub.get_rooms_for_user(user)},
            )
            return

        if parsed.path == "/api/rooms/members":
            room_id = str(body.get("room_id", "")).strip()
            member = str(body.get("member", "")).strip()
            res = self.hub.add_member(room_id, user, member)
            self._send_json(HTTPStatus.OK if res["ok"] else HTTPStatus.BAD_REQUEST, res)
            return

        if parsed.path == "/api/rooms/invites/respond":
            room_id = str(body.get("room_id", "")).strip()
            accept = bool(body.get("accept", False))
            res = self.hub.respond_invite(room_id, user, accept)
            self._send_json(HTTPStatus.OK if res["ok"] else HTTPStatus.BAD_REQUEST, res)
            return

        if parsed.path == "/api/rooms/admin":
            room_id = str(body.get("room_id", "")).strip()
            target = str(body.get("target", "")).strip()
            res = self.hub.transfer_admin(room_id, user, target)
            self._send_json(HTTPStatus.OK if res["ok"] else HTTPStatus.BAD_REQUEST, res)
            return

        if parsed.path == "/api/rooms/leave":
            room_id = str(body.get("room_id", "")).strip()
            res = self.hub.leave_room(room_id, user)
            self._send_json(
                HTTPStatus.OK if res["ok"] else HTTPStatus.BAD_REQUEST,
                {**res, "rooms": self.hub.get_rooms_for_user(user)},
            )
            return

        if parsed.path == "/api/read":
            room_id = str(body.get("room_id", LOBBY_ID)).strip() or LOBBY_ID
            if not self.hub.can_access_room(room_id, user):
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "無權存取此群組"})
                return
            ids = self.hub.mark_read(room_id, user)
            self._send_json(HTTPStatus.OK, {"updated_ids": ids})
            return

        room_id = str(body.get("room_id", LOBBY_ID)).strip() or LOBBY_ID
        if not self.hub.can_access_room(room_id, user):
            self._send_json(HTTPStatus.FORBIDDEN, {"error": "無權傳訊到此群組"})
            return
        text = str(body.get("text", "")).strip()[:1000]
        reply_to = body.get("reply_to")
        if not text:
            self._send_json(HTTPStatus.BAD_REQUEST, {"error": "Message text is required"})
            return

        msg = self.hub.publish(room_id, user, text, reply_to=reply_to)
        self._send_json(HTTPStatus.OK, {"message": msg})

    def do_DELETE(self) -> None:
        user = self._require_auth()
        if not user:
            return
        parsed = urlparse(self.path)
        qs = parse_qs(parsed.query)

        if parsed.path == "/api/rooms":
            room_id = (qs.get("room_id", [""])[0] or "").strip()
            res = self.hub.delete_room(room_id, user)
            self._send_json(
                HTTPStatus.OK if res["ok"] else HTTPStatus.BAD_REQUEST,
                {**res, "deleted": res["ok"], "rooms": self.hub.get_rooms_for_user(user)},
            )
            return

        if parsed.path == "/api/rooms/members":
            room_id = (qs.get("room_id", [""])[0] or "").strip()
            member = (qs.get("member", [""])[0] or "").strip()
            res = self.hub.kick_member(room_id, user, member)
            self._send_json(HTTPStatus.OK if res["ok"] else HTTPStatus.BAD_REQUEST, res)
            return

        if parsed.path == "/api/messages":
            room_id = (qs.get("room_id", [LOBBY_ID])[0] or LOBBY_ID).strip()
            msg_id = (qs.get("id", [""])[0] or "").strip()
            if not msg_id:
                self._send_json(HTTPStatus.BAD_REQUEST, {"error": "id is required"})
                return
            if not self.hub.can_access_room(room_id, user):
                self._send_json(HTTPStatus.FORBIDDEN, {"error": "無權存取此群組"})
                return
            res = self.hub.delete_message(room_id, msg_id, user)
            self._send_json(res["status"], {"deleted": res["ok"], **res})
            return

        self._send_json(HTTPStatus.NOT_FOUND, {"error": "Not found"})


def run_server(port: int = 8091) -> None:
    listen_port = int(os.environ.get("PORT", str(port)))
    listen_host = os.environ.get(
        "HOST", "0.0.0.0" if os.environ.get("PORT") else "127.0.0.1"
    )
    server = ThreadingHTTPServer((listen_host, listen_port), ChatHandler)
    print(f"Chatroom running at http://{listen_host}:{listen_port}/")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        server.server_close()


if __name__ == "__main__":
    run_server()
