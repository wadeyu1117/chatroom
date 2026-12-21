# Real-Time Chatroom (即時聊天室)

輕量級、免外部相依套件的即時聊天室（Python 標準函式庫 + Server-Sent Events + 原生前端）。

## 功能特色
- **帳號與安全認證**：支援註冊／登入（密碼至少 8 字元、PBKDF2 雜湊）、`HttpOnly` Session Cookie 驗證、防暴力破解鎖定、全站不重名。
- **公開大廳與自建私密群組**：支援建立同名群組（以獨立 `room_id` 區分）、邀請需對方同意、群組管理員權限（轉交管理員、踢除成員、刪除群組）與主動退出群組。
- **即時互動體驗**：SSE 即時推播、側邊欄未讀藍點、可見範圍精準已讀回執（`✓✓ 已讀`）、引用回覆與刪除訊息。

## 本機啟動與測試
```bash
# 啟動伺服器（預設 http://127.0.0.1:8091/）
python3 server.py

# 執行資安與功能測試
python3 -m unittest test_chatroom.py -v
```
