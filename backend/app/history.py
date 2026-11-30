"""Account-owned snapshots of discussions and editable maps."""
import hashlib
import hmac
import json
import re
import secrets
import sqlite3
import time

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel, Field, field_validator

COOKIE = "perspectives_history"
LIFETIME = 30 * 86400
SCHEMA = """
CREATE TABLE IF NOT EXISTS history_accounts (
    id TEXT PRIMARY KEY, username TEXT UNIQUE NOT NULL, salt TEXT NOT NULL, password TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS history_logins (
    token TEXT PRIMARY KEY, owner TEXT NOT NULL, expires INTEGER NOT NULL
);
CREATE TABLE IF NOT EXISTS history_documents (
    owner TEXT NOT NULL, id TEXT NOT NULL, title TEXT NOT NULL, body TEXT NOT NULL,
    updated INTEGER NOT NULL, PRIMARY KEY (owner, id)
);
"""


class Credentials(BaseModel):
    username: str = Field(min_length=3, max_length=40)
    password: str = Field(min_length=12, max_length=128, repr=False)


class Document(BaseModel):
    title: str = Field(min_length=1, max_length=2000)
    graph: dict
    transcript: list[dict] = Field(max_length=300)

    @field_validator("graph")
    @classmethod
    def check_graph(cls, graph):
        nodes, links = graph.get("nodes"), graph.get("links", [])
        if graph.get("format") != "perspectives-mind-map" or graph.get("version") != 1:
            raise ValueError("导图版本无效")
        if not isinstance(nodes, list) or not 1 <= len(nodes) <= 80 or not isinstance(links, list) or len(links) > 100:
            raise ValueError("导图数据无效")
        for link in links:
            if not isinstance(link, dict) or any(
                not isinstance(link.get(key), str) or not 1 <= len(link[key]) <= 80
                for key in ("from", "document", "node")
            ):
                raise ValueError("关联无效")
        return graph


def digest(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def password_hash(password: str, salt: str) -> str:
    return hashlib.scrypt(password.encode(), salt=bytes.fromhex(salt), n=32768, r=8, p=1, maxmem=64*1024**2).hex()


def router(svc_of, require_secure):
    api = APIRouter(prefix="/api/history")

    def protected(request: Request):
        require_secure(request)
        origin = request.headers.get("origin")
        if origin and origin != f"{request.url.scheme}://{request.url.netloc}":
            raise HTTPException(403, "请从同一站点操作")

    def account(request: Request, svc=Depends(svc_of), _=Depends(protected)):
        token = digest(request.cookies.get(COOKIE, ""))
        row = svc.store._one(
            """SELECT a.id, a.username FROM history_logins l JOIN history_accounts a
               ON a.id=l.owner WHERE l.token=? AND l.expires>?""", (token, int(time.time()))
        )
        if not row:
            raise HTTPException(401, "请先登录")
        return row

    def issue(request, response, store, owner):
        now = int(time.time())
        token = secrets.token_urlsafe(32)
        store._exec("DELETE FROM history_logins WHERE expires<=? OR token=?", (now, digest(request.cookies.get(COOKIE, ""))))
        store._exec("INSERT INTO history_logins VALUES (?, ?, ?)", (digest(token), owner, now + LIFETIME))
        response.set_cookie(COOKIE, token, max_age=LIFETIME, httponly=True,
                            secure=request.url.scheme == "https", samesite="strict", path="/")

    @api.post("/register")
    def register(body: Credentials, request: Request, response: Response, svc=Depends(svc_of), _=Depends(protected)):
        username = body.username.strip().lower()
        if not re.fullmatch(r"[a-z0-9_-]{3,40}", username):
            raise HTTPException(422, "用户名须为 3–40 个英文字母、数字、下划线或连字符")
        owner, salt = secrets.token_hex(16), secrets.token_hex(16)
        try:
            svc.store._exec("INSERT INTO history_accounts VALUES (?, ?, ?, ?)",
                            (owner, username, salt, password_hash(body.password, salt)))
        except sqlite3.IntegrityError:
            raise HTTPException(409, "该用户名已注册") from None
        issue(request, response, svc.store, owner)
        return {"username": username}

    @api.post("/login")
    def login(body: Credentials, request: Request, response: Response, svc=Depends(svc_of), _=Depends(protected)):
        row = svc.store._one("SELECT * FROM history_accounts WHERE username=?", (body.username.strip().lower(),))
        candidate = password_hash(body.password, row["salt"] if row else "00"*16)
        if not row or not hmac.compare_digest(row["password"], candidate):
            raise HTTPException(401, "用户名或密码错误")
        issue(request, response, svc.store, row["id"])
        return {"username": row["username"]}

    @api.post("/logout")
    def logout(request: Request, response: Response, svc=Depends(svc_of), _=Depends(protected)):
        svc.store._exec("DELETE FROM history_logins WHERE token=?", (digest(request.cookies.get(COOKIE, "")),))
        response.delete_cookie(COOKIE, path="/", secure=request.url.scheme == "https", httponly=True, samesite="strict")
        return {"ok": True}

    @api.get("/me")
    def me(user=Depends(account)):
        return {"username": user["username"]}

    @api.get("/documents")
    def documents(svc=Depends(svc_of), user=Depends(account)):
        return svc.store._all("SELECT id, title, updated FROM history_documents WHERE owner=? ORDER BY updated DESC, id", (user["id"],))

    @api.get("/documents/{doc_id}")
    def read(doc_id: str, svc=Depends(svc_of), user=Depends(account)):
        row = svc.store._one("SELECT body FROM history_documents WHERE owner=? AND id=?", (user["id"], doc_id))
        if not row:
            raise HTTPException(404, "找不到这份讨论")
        return json.loads(row["body"])

    @api.put("/documents/{doc_id}")
    def save(doc_id: str, body: Document, svc=Depends(svc_of), user=Depends(account)):
        if not re.fullmatch(r"[a-zA-Z0-9_-]{1,80}", doc_id):
            raise HTTPException(422, "讨论编号无效")
        data = body.model_dump_json()
        if len(data.encode()) > 512_000:
            raise HTTPException(413, "讨论记录过大")
        svc.store._exec(
            """INSERT INTO history_documents VALUES (?, ?, ?, ?, ?)
               ON CONFLICT(owner, id) DO UPDATE SET title=excluded.title, body=excluded.body, updated=excluded.updated""",
            (user["id"], doc_id, body.title, data, int(time.time()))
        )
        return {"ok": True}

    @api.delete("/documents/{doc_id}")
    def delete(doc_id: str, svc=Depends(svc_of), user=Depends(account)):
        svc.store._exec("DELETE FROM history_documents WHERE owner=? AND id=?", (user["id"], doc_id))
        return {"ok": True}

    return api
