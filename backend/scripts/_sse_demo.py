"""手动抓一次 SSE：注册 → 登录 → 建会话 → 发消息 → 打印原始行。"""
import time

import httpx

BASE = "http://localhost:8001"
username = "sse_student_%d" % int(time.time())

with httpx.Client(base_url=BASE, timeout=60) as c:
    c.post("/api/v1/auth/register", json={"username": username, "password": "test123456"})
    token = c.post(
        "/api/v1/auth/login", json={"username": username, "password": "test123456"}
    ).json()["access_token"]
    headers = {"Authorization": "Bearer " + token}   # ← 注意这里：前缀在这儿拼

    session_id = c.post(
        "/api/v1/chat/sessions", json={"title": "sse-demo"}, headers=headers
    ).json()["id"]
    print("SESSION:", session_id)

    with c.stream(
        "POST",
        "/api/v1/chat/sessions/%s/messages" % session_id,
        json={"content": "现在有多少岗位"},
        headers=headers,
    ) as resp:
        print("HTTP:", resp.status_code)
        for i, line in enumerate(resp.iter_lines(), 1):
            if line.strip():
                print("RAW %02d | %s" % (i, line))
