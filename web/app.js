const nickDisplayEl = document.getElementById("nickDisplay");
const logoutBtnEl = document.getElementById("logoutBtn");
const authModalEl = document.getElementById("authModal");
const authFormEl = document.getElementById("authForm");
const authNameInputEl = document.getElementById("authNameInput");
const authPassInputEl = document.getElementById("authPassInput");
const togglePassBtnEl = document.getElementById("togglePassBtn");
const authHintEl = document.getElementById("authHint");
const authSubmitBtnEl = document.getElementById("authSubmitBtn");
const tabRegisterEl = document.getElementById("tabRegister");
const tabLoginEl = document.getElementById("tabLogin");
const googleSignInWrapEl = document.getElementById("googleSignInWrap");
const googleFallbackBtnEl = document.getElementById("googleFallbackBtn");
const googleNoteEl = document.getElementById("googleNote");
const googleNameFormEl = document.getElementById("googleNameForm");
const googleNameHintEl = document.getElementById("googleNameHint");
const googleNameInputEl = document.getElementById("googleNameInput");
const googleNameCancelBtnEl = document.getElementById("googleNameCancelBtn");
const roomListEl = document.getElementById("roomList");
const invitesBoxEl = document.getElementById("invitesBox");
const invitesListEl = document.getElementById("invitesList");
const roomTitleEl = document.getElementById("roomTitle");
const membersBarEl = document.getElementById("membersBar");
const inviteFormEl = document.getElementById("inviteForm");
const inviteInputEl = document.getElementById("inviteInput");
const inviteFeedbackEl = document.getElementById("inviteFeedback");
const leaveRoomBtnEl = document.getElementById("leaveRoomBtn");
const messagesEl = document.getElementById("messages");
const composerFormEl = document.getElementById("composerForm");
const msgInputEl = document.getElementById("msgInput");
const connStatusEl = document.getElementById("connStatus");
const emojiBarEl = document.getElementById("emojiBar");
const createRoomBtnEl = document.getElementById("createRoomBtn");
const createRoomFormEl = document.getElementById("createRoomForm");
const newRoomInputEl = document.getElementById("newRoomInput");
const replyPreviewEl = document.getElementById("replyPreview");
const replyPreviewTextEl = document.getElementById("replyPreviewText");
const cancelReplyBtnEl = document.getElementById("cancelReplyBtn");
const bgThemeSelectEl = document.getElementById("bgThemeSelect");
const themeSwatchesEl = document.getElementById("themeSwatches");
const onlineCountEl = document.getElementById("onlineCount");
const onlineListEl = document.getElementById("onlineList");

const BG_THEMES = [
  { id: "midnight", name: "1. 深夜極光（預設）", preview: "#0f172a" },
  { id: "ocean", name: "2. 深海蔚藍", preview: "#0c4a6e" },
  { id: "forest", name: "3. 抹茶森林", preview: "#064e3b" },
  { id: "sakura", name: "4. 櫻花夜幕", preview: "#500724" },
  { id: "sunset", name: "5. 日落餘暉", preview: "#7c2d12" },
  { id: "lavender", name: "6. 星空紫霧", preview: "#312e81" },
  { id: "cyber", name: "7. 賽博霓虹", preview: "#0ea5e9" },
  { id: "coffee", name: "8. 焦糖咖啡", preview: "#3c2a21" },
  { id: "cloud", name: "9. 極簡雲白（淺色）", preview: "#e2e8f0" },
  { id: "mint", name: "10. 晨曦薄荷（淺色）", preview: "#a7f3d0" },
];

function applyTheme(themeId) {
  const valid = BG_THEMES.some((t) => t.id === themeId) ? themeId : "midnight";
  if (valid === "midnight") {
    document.documentElement.removeAttribute("data-theme");
  } else {
    document.documentElement.setAttribute("data-theme", valid);
  }
  localStorage.setItem("chatroom_bg_theme", valid);
  if (bgThemeSelectEl) bgThemeSelectEl.value = valid;
  if (themeSwatchesEl) {
    themeSwatchesEl.querySelectorAll(".theme-swatch").forEach((btn) => {
      btn.classList.toggle("active", btn.dataset.themeId === valid);
    });
  }
}

function initThemeSelector() {
  if (!bgThemeSelectEl || !themeSwatchesEl) return;
  bgThemeSelectEl.innerHTML = "";
  themeSwatchesEl.innerHTML = "";
  BG_THEMES.forEach((t) => {
    const opt = document.createElement("option");
    opt.value = t.id;
    opt.textContent = t.name;
    bgThemeSelectEl.appendChild(opt);

    const swatch = document.createElement("button");
    swatch.type = "button";
    swatch.className = "theme-swatch";
    swatch.dataset.themeId = t.id;
    swatch.title = t.name;
    swatch.setAttribute("aria-label", t.name);
    swatch.style.background = t.preview;
    swatch.addEventListener("click", () => applyTheme(t.id));
    themeSwatchesEl.appendChild(swatch);
  });
  bgThemeSelectEl.addEventListener("change", () => applyTheme(bgThemeSelectEl.value));
  const saved = localStorage.getItem("chatroom_bg_theme") || "midnight";
  applyTheme(saved);
}

initThemeSelector();

let currentRoomId = "lobby";
let eventSource = null;
let myNick = "";
let authMode = "register";
let roomsCache = [];
let replyTo = null;
let pendingInviteTarget = "";
const messageNodes = new Map();

function setAuthMode(mode) {
  authMode = mode;
  tabRegisterEl.classList.toggle("active", mode === "register");
  tabLoginEl.classList.toggle("active", mode === "login");
  authHintEl.style.color = "";
  if (mode === "register") {
    authHintEl.textContent = "請建立你的名稱與密碼（密碼至少 8 個字元），以後進入需使用此名稱與密碼登入。";
    authSubmitBtnEl.textContent = "建立並進入聊天室";
  } else {
    authHintEl.textContent = "請輸入你先前建立的名稱與密碼登入。";
    authSubmitBtnEl.textContent = "登入聊天室";
  }
}

tabRegisterEl.addEventListener("click", () => setAuthMode("register"));
tabLoginEl.addEventListener("click", () => setAuthMode("login"));
togglePassBtnEl.addEventListener("click", () => {
  const show = authPassInputEl.type === "password";
  authPassInputEl.type = show ? "text" : "password";
  togglePassBtnEl.textContent = show ? "🙈" : "👁";
});

function loadGoogleGsiScript() {
  if (window.google?.accounts?.id) return Promise.resolve();
  return new Promise((resolve, reject) => {
    const existing = document.querySelector('script[src="https://accounts.google.com/gsi/client"]');
    if (existing) {
      existing.addEventListener("load", () => resolve(), { once: true });
      existing.addEventListener("error", reject, { once: true });
      return;
    }
    const script = document.createElement("script");
    script.src = "https://accounts.google.com/gsi/client";
    script.async = true;
    script.defer = true;
    script.onload = () => resolve();
    script.onerror = reject;
    document.head.appendChild(script);
  });
}

async function ensureAuthenticated() {
  const me = await fetch("/api/auth/me").then((r) => r.json()).catch(() => ({ authenticated: false }));
  if (me.authenticated && me.name) {
    myNick = me.name;
    nickDisplayEl.textContent = myNick;
    logoutBtnEl.hidden = false;
    authModalEl.hidden = true;
    return myNick;
  }

  setAuthMode("register");
  authFormEl.hidden = false;
  googleNameFormEl.hidden = true;
  authModalEl.hidden = false;
  authNameInputEl.focus();

  return new Promise((resolve) => {
    let pendingGoogleCredential = "";

    const finishAuth = (name) => {
      myNick = name;
      nickDisplayEl.textContent = myNick;
      logoutBtnEl.hidden = false;
      authModalEl.hidden = true;
      authFormEl.removeEventListener("submit", onSubmit);
      googleNameFormEl.removeEventListener("submit", onGoogleNameSubmit);
      resolve(myNick);
    };

    const submitGoogleAuth = async (credential, preferredName = "") => {
      const res = await fetch("/api/auth/google", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ credential, name: preferredName }),
      });
      const data = await res.json().catch(() => ({}));
      if (res.ok && data.ok) {
        finishAuth(data.name);
        return;
      }
      if (data.needs_name) {
        pendingGoogleCredential = credential;
        authFormEl.hidden = true;
        googleNameFormEl.hidden = false;
        if (data.suggested_name && !googleNameInputEl.value) {
          googleNameInputEl.value = data.suggested_name;
        }
        googleNameHintEl.style.color = data.error ? "#fca5a5" : "";
        googleNameHintEl.textContent =
          data.error ||
          `已驗證 Gmail（${data.email || ""}），請確認或修改你在聊天室中顯示的名稱：`;
        googleNameInputEl.focus();
        return;
      }
      googleNoteEl.hidden = false;
      googleNoteEl.style.color = "#fca5a5";
      googleNoteEl.textContent = data.error || "Gmail 登入失敗，請再試一次";
    };

    const onGoogleNameSubmit = async (e) => {
      e.preventDefault();
      const name = googleNameInputEl.value.trim();
      if (!name || !pendingGoogleCredential) return;
      await submitGoogleAuth(pendingGoogleCredential, name);
    };
    googleNameFormEl.addEventListener("submit", onGoogleNameSubmit);
    googleNameCancelBtnEl.onclick = () => {
      pendingGoogleCredential = "";
      googleNameInputEl.value = "";
      googleNameFormEl.hidden = true;
      authFormEl.hidden = false;
    };

    if (me.google_enabled && me.google_client_id) {
      googleFallbackBtnEl.hidden = true;
      googleNoteEl.hidden = true;
      loadGoogleGsiScript()
        .then(() => {
          window.google.accounts.id.initialize({
            client_id: me.google_client_id,
            callback: (resp) => {
              if (resp?.credential) {
                submitGoogleAuth(resp.credential);
              }
            },
          });
          googleSignInWrapEl.innerHTML = "";
          window.google.accounts.id.renderButton(googleSignInWrapEl, {
            theme: "outline",
            size: "large",
            text: "signin_with",
            shape: "pill",
            width: 300,
          });
        })
        .catch(() => {
          googleFallbackBtnEl.hidden = false;
          googleFallbackBtnEl.onclick = () => {
            googleNoteEl.hidden = false;
            googleNoteEl.style.color = "#fca5a5";
            googleNoteEl.textContent = "無法載入 Google 登入元件，請檢查網路連線或瀏覽器廣告攔截設定。";
          };
        });
    } else {
      googleSignInWrapEl.innerHTML = "";
      googleFallbackBtnEl.hidden = false;
      googleFallbackBtnEl.onclick = () => {
        googleNoteEl.hidden = false;
        googleNoteEl.style.color = "#fca5a5";
        googleNoteEl.textContent =
          "尚未設定 Google OAuth Client ID（GOOGLE_CLIENT_ID），請先於伺服器環境變數設定後即可使用 Gmail 登入。";
      };
    }

    const onSubmit = async (e) => {
      e.preventDefault();
      const name = authNameInputEl.value.trim();
      const password = authPassInputEl.value;
      if (!name) return;
      if (password.length < 8) {
        authHintEl.textContent = "密碼至少需要 8 個字元！";
        authHintEl.style.color = "#fca5a5";
        authPassInputEl.focus();
        return;
      }

      const endpoint = authMode === "register" ? "/api/auth/register" : "/api/auth/login";
      const res = await fetch(endpoint, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ name, password }),
      });
      const data = await res.json().catch(() => ({}));
      if (!res.ok || !data.ok) {
        authHintEl.textContent = data.error || "登入失敗，請再試一次";
        authHintEl.style.color = "#fca5a5";
        return;
      }

      finishAuth(data.name);
    };
    authFormEl.addEventListener("submit", onSubmit);
  });
}

logoutBtnEl.addEventListener("click", async () => {
  await fetch("/api/auth/logout", { method: "POST" }).catch(() => {});
  window.location.reload();
});

async function refreshRooms() {
  const res = await fetch("/api/rooms");
  if (res.status === 401) {
    window.location.reload();
    return;
  }
  const { rooms, invites = [], online_users = [] } = await res.json();
  roomsCache = rooms;
  if (!roomsCache.some((r) => r.id === currentRoomId)) {
    await switchRoom("lobby");
    return;
  }
  renderRooms(rooms);
  renderInvites(invites);
  renderOnlineUsers(online_users);
  updateRoomHeader();
}

function renderOnlineUsers(users) {
  if (!onlineListEl || !onlineCountEl) return;
  const list = Array.isArray(users) ? users : [];
  onlineCountEl.textContent = String(list.length);
  onlineListEl.innerHTML = "";
  list.forEach((name) => {
    const li = document.createElement("li");
    li.className = "online-item";
    const dot = document.createElement("span");
    dot.className = "online-dot";
    const label = document.createElement("span");
    label.textContent = name === myNick ? `${name}（我）` : name;
    li.appendChild(dot);
    li.appendChild(label);
    onlineListEl.appendChild(li);
  });
}

function renderInvites(invites) {
  if (!invites.length) {
    invitesBoxEl.hidden = true;
    invitesListEl.innerHTML = "";
    return;
  }
  invitesBoxEl.hidden = false;
  invitesListEl.innerHTML = "";
  for (const inv of invites) {
    const card = document.createElement("div");
    card.className = "invite-card";
    const text = document.createElement("div");
    text.textContent = `「${inv.from}」邀請你加入「${inv.room_name}」`;
    card.appendChild(text);

    const actions = document.createElement("div");
    actions.className = "invite-actions";
    const acceptBtn = document.createElement("button");
    acceptBtn.type = "button";
    acceptBtn.className = "invite-accept";
    acceptBtn.textContent = "同意";
    acceptBtn.addEventListener("click", async () => {
      await fetch("/api/rooms/invites/respond", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ room_id: inv.room_id, accept: true }),
      });
      await refreshRooms();
      await switchRoom(inv.room_id);
    });

    const rejectBtn = document.createElement("button");
    rejectBtn.type = "button";
    rejectBtn.className = "invite-reject";
    rejectBtn.textContent = "拒絕";
    rejectBtn.addEventListener("click", async () => {
      await fetch("/api/rooms/invites/respond", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ room_id: inv.room_id, accept: false }),
      });
      await refreshRooms();
    });

    actions.appendChild(acceptBtn);
    actions.appendChild(rejectBtn);
    card.appendChild(actions);
    invitesListEl.appendChild(card);
  }
}

async function init() {
  await ensureAuthenticated();
  await refreshRooms();
  await switchRoom(roomsCache[0]?.id || "lobby");
  setInterval(refreshRooms, 2000);
}

function updateRoomHeader() {
  const info = roomsCache.find((r) => r.id === currentRoomId);
  roomTitleEl.textContent = info ? info.name : "大廳";
  membersBarEl.innerHTML = "";
  if (!info || !info.is_private) {
    inviteFormEl.hidden = true;
    leaveRoomBtnEl.hidden = true;
    inviteFeedbackEl.hidden = true;
    membersBarEl.textContent = "公開頻道";
    return;
  }

  const isAdmin = info.admin === myNick;
  inviteFormEl.hidden = !isAdmin;
  leaveRoomBtnEl.hidden = false;
  if (pendingInviteTarget && info.members.includes(pendingInviteTarget)) {
    pendingInviteTarget = "";
    inviteFeedbackEl.hidden = true;
  }

  for (const m of info.members) {
    const chip = document.createElement("span");
    const mIsAdmin = m === info.admin;
    chip.className = `member-chip ${mIsAdmin ? "admin" : ""}`;
    chip.textContent = mIsAdmin ? `${m} (管理員)` : m;

    if (isAdmin && m !== myNick) {
      const promoteBtn = document.createElement("button");
      promoteBtn.type = "button";
      promoteBtn.className = "chip-btn";
      promoteBtn.textContent = "設為管理員";
      promoteBtn.addEventListener("click", async () => {
        await fetch("/api/rooms/admin", {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify({ room_id: currentRoomId, target: m }),
        });
        await refreshRooms();
      });

      const kickBtn = document.createElement("button");
      kickBtn.type = "button";
      kickBtn.className = "chip-btn kick";
      kickBtn.textContent = "踢出";
      kickBtn.addEventListener("click", async () => {
        await fetch(
          `/api/rooms/members?room_id=${encodeURIComponent(currentRoomId)}&member=${encodeURIComponent(m)}`,
          { method: "DELETE" }
        );
        await refreshRooms();
      });
      chip.appendChild(promoteBtn);
      chip.appendChild(kickBtn);
    }
    membersBarEl.appendChild(chip);
  }
}

function renderRooms(rooms) {
  roomListEl.innerHTML = "";
  for (const r of rooms) {
    const item = document.createElement("div");
    item.className = "room-item";

    const btn = document.createElement("button");
    btn.type = "button";
    btn.className = `room-btn ${r.id === currentRoomId ? "active" : ""}`;

    const nameSpan = document.createElement("span");
    nameSpan.textContent = r.name;
    btn.appendChild(nameSpan);

    if (r.unread_count > 0 && r.id !== currentRoomId) {
      const dot = document.createElement("span");
      dot.className = "unread-dot";
      dot.title = `${r.unread_count} 則未讀訊息`;
      btn.appendChild(dot);
    }

    btn.addEventListener("click", () => switchRoom(r.id));
    item.appendChild(btn);

    if (r.is_private && r.admin === myNick) {
      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "del-room-btn";
      delBtn.title = `刪除群組「${r.name}」`;
      delBtn.textContent = "🗑";
      delBtn.addEventListener("click", async () => {
        const res = await fetch(
          `/api/rooms?room_id=${encodeURIComponent(r.id)}`,
          { method: "DELETE" }
        );
        if (res.ok) {
          const data = await res.json();
          roomsCache = data.rooms;
          if (currentRoomId === r.id) {
            await switchRoom("lobby");
          }
          renderRooms(data.rooms);
        }
      });
      item.appendChild(delBtn);
    }

    roomListEl.appendChild(item);
  }
}

function isActuallyViewingMessages() {
  if (document.visibilityState !== "visible" || !document.hasFocus()) {
    return false;
  }
  const distFromBottom =
    messagesEl.scrollHeight - messagesEl.scrollTop - messagesEl.clientHeight;
  return distFromBottom < 80;
}

async function markRoomRead() {
  if (!myNick || !isActuallyViewingMessages()) return;
  await fetch("/api/read", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ room_id: currentRoomId }),
  }).catch(() => {});
}

window.addEventListener("focus", () => markRoomRead());
document.addEventListener("visibilitychange", () => markRoomRead());
messagesEl.addEventListener("scroll", () => markRoomRead());

async function switchRoom(roomId) {
  currentRoomId = roomId;
  inviteFeedbackEl.hidden = true;
  clearReply();
  updateRoomHeader();

  messageNodes.clear();
  messagesEl.innerHTML = "";

  const res = await fetch(`/api/messages?room_id=${encodeURIComponent(roomId)}`);
  if (!res.ok) return;
  const { messages } = await res.json();
  messages.forEach(appendMessage);
  await markRoomRead();
  await refreshRooms();

  if (eventSource) eventSource.close();
  eventSource = new EventSource(`/api/stream?room_id=${encodeURIComponent(roomId)}`);
  eventSource.onopen = () => {
    connStatusEl.textContent = "● 即時已連線";
    connStatusEl.style.color = "#34d399";
  };
  eventSource.onmessage = (e) => {
    try {
      const evt = JSON.parse(e.data);
      if (evt.type === "message" && evt.message) {
        appendMessage(evt.message);
        if (!evt.message.system && evt.message.sender !== myNick) {
          markRoomRead();
        }
      } else if (evt.type === "delete_message" && evt.id) {
        removeMessageNode(evt.id);
      } else if (evt.type === "read_receipt" && Array.isArray(evt.ids)) {
        updateReadReceipts(evt.ids, evt.reader);
      } else if (evt.type === "presence" && Array.isArray(evt.online_users)) {
        renderOnlineUsers(evt.online_users);
      } else if (evt.type === "members_updated") {
        if (evt.kicked === myNick) {
          switchRoom("lobby");
        } else {
          refreshRooms();
        }
      }
    } catch {
      // ignore malformed event
    }
  };
  eventSource.onerror = () => {
    connStatusEl.textContent = "○ 重新連線中...";
    connStatusEl.style.color = "#fbbf24";
  };
}

function setReply(msg) {
  replyTo = { id: msg.id, sender: msg.sender, text: msg.text };
  replyPreviewTextEl.textContent = `${msg.sender}：${msg.text.slice(0, 50)}`;
  replyPreviewEl.hidden = false;
  msgInputEl.focus();
}

function clearReply() {
  replyTo = null;
  replyPreviewEl.hidden = true;
  replyPreviewTextEl.textContent = "";
}

cancelReplyBtnEl.addEventListener("click", clearReply);

function formatReadLabel(readBy) {
  const count = readBy.length;
  return count > 0 ? `✓✓ 已讀 (${count})` : "";
}

function appendMessage(msg) {
  if (!msg || messageNodes.has(msg.id)) return;

  const isSelf = !msg.system && msg.sender === myNick;
  const info = roomsCache.find((r) => r.id === currentRoomId);
  const canDelete = isSelf || (info && info.admin === myNick);

  const row = document.createElement("div");
  row.className = msg.system ? "msg-row system" : `msg-row ${isSelf ? "self" : "other"}`;

  if (!msg.system) {
    const meta = document.createElement("div");
    meta.className = "msg-meta";
    const label = document.createElement("span");
    label.textContent = `${msg.sender} · ${msg.time}`;
    meta.appendChild(label);

    const replyBtn = document.createElement("button");
    replyBtn.type = "button";
    replyBtn.className = "del-msg-btn";
    replyBtn.textContent = "↩";
    replyBtn.title = "引用此訊息";
    replyBtn.addEventListener("click", () => setReply(msg));
    meta.appendChild(replyBtn);

    if (canDelete) {
      const delBtn = document.createElement("button");
      delBtn.type = "button";
      delBtn.className = "del-msg-btn";
      delBtn.textContent = "刪除";
      delBtn.addEventListener("click", async () => {
        const res = await fetch(
          `/api/messages?room_id=${encodeURIComponent(currentRoomId)}&id=${encodeURIComponent(msg.id)}`,
          { method: "DELETE" }
        );
        if (res.ok) removeMessageNode(msg.id);
      });
      meta.appendChild(delBtn);
    }
    row.appendChild(meta);
  }

  const bubble = document.createElement("div");
  bubble.className = "msg-bubble";
  if (msg.reply_to && msg.reply_to.text) {
    const quote = document.createElement("div");
    quote.className = "reply-quote";
    quote.textContent = `${msg.reply_to.sender}：${msg.reply_to.text}`;
    bubble.appendChild(quote);
  }
  const textNode = document.createElement("div");
  textNode.textContent = msg.text;
  bubble.appendChild(textNode);
  row.appendChild(bubble);

  let readBadge = null;
  const readBy = Array.isArray(msg.read_by) ? [...msg.read_by] : [];
  if (isSelf) {
    readBadge = document.createElement("span");
    readBadge.className = `read-badge ${readBy.length > 0 ? "read" : ""}`;
    readBadge.textContent = formatReadLabel(readBy);
    row.appendChild(readBadge);
  }

  messageNodes.set(msg.id, { row, readBadge, readBy });
  messagesEl.appendChild(row);
  messagesEl.scrollTop = messagesEl.scrollHeight;
}

function removeMessageNode(id) {
  const entry = messageNodes.get(id);
  if (!entry) return;
  entry.row.remove();
  messageNodes.delete(id);
}

function updateReadReceipts(ids, reader) {
  for (const id of ids) {
    const entry = messageNodes.get(id);
    if (!entry || !entry.readBadge) continue;
    if (reader && !entry.readBy.includes(reader)) {
      entry.readBy.push(reader);
    }
    entry.readBadge.classList.toggle("read", entry.readBy.length > 0);
    entry.readBadge.textContent = formatReadLabel(entry.readBy);
  }
}

composerFormEl.addEventListener("submit", async (e) => {
  e.preventDefault();
  const text = msgInputEl.value.trim();
  if (!text || !myNick) return;
  msgInputEl.value = "";
  const payload = { room_id: currentRoomId, text };
  if (replyTo) {
    payload.reply_to = replyTo;
    clearReply();
  }

  const res = await fetch("/api/messages", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(payload),
  });
  if (res.ok) {
    const { message } = await res.json();
    appendMessage(message);
  }
});

emojiBarEl.addEventListener("click", (e) => {
  const btn = e.target.closest("button[data-emoji]");
  if (!btn) return;
  msgInputEl.value += btn.dataset.emoji;
  msgInputEl.focus();
});

createRoomBtnEl.addEventListener("click", () => {
  createRoomFormEl.hidden = !createRoomFormEl.hidden;
  if (!createRoomFormEl.hidden) newRoomInputEl.focus();
});

createRoomFormEl.addEventListener("submit", async (e) => {
  e.preventDefault();
  const name = newRoomInputEl.value.trim();
  if (!name) return;
  const res = await fetch("/api/rooms", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ name }),
  });
  if (res.ok) {
    const { room, rooms } = await res.json();
    newRoomInputEl.value = "";
    createRoomFormEl.hidden = true;
    roomsCache = rooms;
    renderRooms(rooms);
    await switchRoom(room.id);
  }
});

inviteFormEl.addEventListener("submit", async (e) => {
  e.preventDefault();
  const member = inviteInputEl.value.trim();
  if (!member) return;
  const res = await fetch("/api/rooms/members", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ room_id: currentRoomId, member }),
  });
  const data = await res.json();
  if (!res.ok || !data.ok) {
    inviteFeedbackEl.textContent = data.error || "邀請失敗";
    inviteFeedbackEl.style.background = "rgb(239 68 68 / 0.16)";
    inviteFeedbackEl.style.color = "#fca5a5";
    inviteFeedbackEl.hidden = false;
    return;
  }
  pendingInviteTarget = member;
  inviteFeedbackEl.textContent = `已送出邀請給「${member}」，等待對方同意`;
  inviteFeedbackEl.style.background = "rgb(5 150 105 / 0.2)";
  inviteFeedbackEl.style.color = "#6ee7b7";
  inviteFeedbackEl.hidden = false;
  inviteInputEl.value = "";
  await refreshRooms();
});

leaveRoomBtnEl.addEventListener("click", async () => {
  const res = await fetch("/api/rooms/leave", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ room_id: currentRoomId }),
  });
  if (res.ok) {
    const data = await res.json();
    roomsCache = data.rooms;
    await switchRoom("lobby");
  }
});

init();
