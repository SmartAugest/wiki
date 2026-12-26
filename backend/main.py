from datetime import datetime, timedelta, timezone
import hashlib
import hmac
import secrets
from uuid import uuid4

from fastapi import Depends, FastAPI, HTTPException, Request, Response
from pydantic import BaseModel, Field
from workers import WorkerEntrypoint, asgi

app = FastAPI(title="拾页 Wiki API", docs_url=None, redoc_url=None)
_schema_ready = False
PASSWORD_ITERATIONS = 120_000
SESSION_DAYS = 30
SESSION_COOKIE = "shiye_session"


def now():
    return datetime.now(timezone.utc).isoformat()


def native(value):
    return value.to_py() if hasattr(value, "to_py") else value


def database(request: Request):
    return request.scope["env"].DB


async def first(db, sql, *args):
    stmt = db.prepare(sql)
    if args:
        stmt = stmt.bind(*args)
    result = await stmt.first()
    return native(result) if result is not None else None


async def rows(db, sql, *args):
    stmt = db.prepare(sql)
    if args:
        stmt = stmt.bind(*args)
    result = native(await stmt.all())
    return result.get("results", [])


async def execute(db, sql, *args):
    stmt = db.prepare(sql)
    if args:
        stmt = stmt.bind(*args)
    await stmt.run()


async def ensure_schema(request: Request):
    global _schema_ready
    db = database(request)
    if not _schema_ready:
        await execute(db, """CREATE TABLE IF NOT EXISTS users (
            id TEXT PRIMARY KEY,
            username TEXT NOT NULL COLLATE NOCASE UNIQUE,
            password_hash TEXT NOT NULL,
            created_at TEXT NOT NULL
        )""")
        await execute(db, """CREATE TABLE IF NOT EXISTS sessions (
            token_hash TEXT PRIMARY KEY,
            user_id TEXT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
            expires_at INTEGER NOT NULL
        )""")
        await execute(db, "CREATE INDEX IF NOT EXISTS sessions_expiry ON sessions(expires_at)")
        await execute(db, """CREATE TABLE IF NOT EXISTS articles (
            id TEXT PRIMARY KEY,
            owner_id TEXT REFERENCES users(id) ON DELETE CASCADE,
            title TEXT NOT NULL,
            category TEXT NOT NULL,
            content TEXT NOT NULL,
            revision INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )""")
        columns = await rows(db, "PRAGMA table_info(articles)")
        if not any(column.get("name") == "owner_id" for column in columns):
            await execute(db, "ALTER TABLE articles ADD COLUMN owner_id TEXT REFERENCES users(id) ON DELETE CASCADE")
        await execute(db, "CREATE INDEX IF NOT EXISTS articles_owner_updated ON articles(owner_id, updated_at DESC)")
        _schema_ready = True
    return db


def password_digest(password: str, salt: bytes | None = None):
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, PASSWORD_ITERATIONS)
    return f"pbkdf2_sha256${PASSWORD_ITERATIONS}${salt.hex()}${digest.hex()}"


def verify_password(password: str, stored: str):
    try:
        algorithm, iterations_text, salt_hex, expected_hex = stored.split("$", 3)
        iterations = int(iterations_text)
        if algorithm != "pbkdf2_sha256" or not 100_000 <= iterations <= 600_000:
            return False
        actual = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), bytes.fromhex(salt_hex), iterations)
        return hmac.compare_digest(actual.hex(), expected_hex)
    except (ValueError, TypeError):
        return False


def token_hash(token: str):
    return hashlib.sha256(token.encode("utf-8")).hexdigest()


def set_session_cookie(response: Response, token: str):
    response.set_cookie(
        SESSION_COOKIE,
        token,
        max_age=SESSION_DAYS * 24 * 60 * 60,
        httponly=True,
        secure=True,
        samesite="lax",
        path="/",
    )


async def create_session(db, user_id: str, response: Response):
    token = secrets.token_urlsafe(32)
    expires_at = int((datetime.now(timezone.utc) + timedelta(days=SESSION_DAYS)).timestamp())
    await execute(db, "INSERT INTO sessions(token_hash,user_id,expires_at) VALUES(?,?,?)",
        token_hash(token), user_id, expires_at)
    set_session_cookie(response, token)


async def session_user(request: Request):
    db = await ensure_schema(request)
    token = request.cookies.get(SESSION_COOKIE)
    if not token:
        return None
    result = await first(db, """SELECT users.id, users.username, sessions.expires_at
        FROM sessions JOIN users ON users.id=sessions.user_id WHERE sessions.token_hash=?""", token_hash(token))
    if not result:
        return None
    if result["expires_at"] <= int(datetime.now(timezone.utc).timestamp()):
        await execute(db, "DELETE FROM sessions WHERE token_hash=?", token_hash(token))
        return None
    return result


async def require_user(request: Request):
    user = await session_user(request)
    if not user:
        raise HTTPException(401, "请先登录")
    return user["id"]


class Credentials(BaseModel):
    username: str = Field(min_length=3, max_length=50, pattern=r"^[\w.@+-]+$")
    password: str = Field(min_length=12, max_length=128)


class ArticleInput(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    category: str = Field(min_length=1, max_length=40)
    content: str = Field(min_length=1, max_length=200000)


@app.get("/api/health")
async def health(request: Request):
    await first(await ensure_schema(request), "SELECT 1 AS ok")
    return {"status": "ok", "database": "connected"}


@app.get("/api/auth/me")
async def auth_me(request: Request):
    user = await session_user(request)
    return {"authenticated": bool(user), "username": user["username"] if user else None}


@app.post("/api/auth/register", status_code=201)
async def register(data: Credentials, request: Request, response: Response):
    db = await ensure_schema(request)
    username = data.username.strip()
    if len(username) < 3:
        raise HTTPException(422, "用户名至少需要 3 个字符")
    if await first(db, "SELECT id FROM users WHERE username=?", username):
        raise HTTPException(409, "这个用户名已被使用")
    user_id = str(uuid4())
    try:
        await execute(db, "INSERT INTO users(id,username,password_hash,created_at) VALUES(?,?,?,?)",
            user_id, username, password_digest(data.password), now())
    except Exception:
        raise HTTPException(409, "这个用户名已被使用") from None
    # Assign pre-authentication articles to the first account; later accounts stay private.
    await execute(db, "UPDATE articles SET owner_id=? WHERE owner_id IS NULL", user_id)
    await create_session(db, user_id, response)
    return {"username": username}


@app.post("/api/auth/login")
async def login(data: Credentials, request: Request, response: Response):
    db = await ensure_schema(request)
    user = await first(db, "SELECT id,username,password_hash FROM users WHERE username=?", data.username.strip())
    if not user or not verify_password(data.password, user["password_hash"]):
        raise HTTPException(401, "用户名或密码不正确")
    await create_session(db, user["id"], response)
    return {"username": user["username"]}


@app.post("/api/auth/logout", status_code=204)
async def logout(request: Request, response: Response):
    token = request.cookies.get(SESSION_COOKIE)
    if token:
        await execute(await ensure_schema(request), "DELETE FROM sessions WHERE token_hash=?", token_hash(token))
    response.delete_cookie(SESSION_COOKIE, path="/", httponly=True, secure=True, samesite="lax")
    return response


@app.get("/api/articles")
async def list_articles(request: Request, q: str = "", category: str = "", user_id: str = Depends(require_user)):
    db = await ensure_schema(request)
    pattern = "%" + q + "%"
    return await rows(db, """SELECT id,title,category,revision,created_at,updated_at,
        substr(content,1,240) AS excerpt FROM articles WHERE owner_id=?
        AND (? = '' OR title LIKE ? OR content LIKE ? OR category LIKE ?)
        AND (? = '' OR category = ?) ORDER BY updated_at DESC LIMIT 500""",
        user_id, q, pattern, pattern, pattern, category, category)


@app.get("/api/articles/{article_id}")
async def get_article(article_id: str, request: Request, user_id: str = Depends(require_user)):
    article = await first(await ensure_schema(request),
        "SELECT * FROM articles WHERE id=? AND owner_id=?", article_id, user_id)
    if not article:
        raise HTTPException(404, "文章不存在")
    return article


@app.post("/api/articles", status_code=201)
async def create_article(data: ArticleInput, request: Request, user_id: str = Depends(require_user)):
    article_id, stamp = str(uuid4()), now()
    await execute(await ensure_schema(request),
        "INSERT INTO articles(id,owner_id,title,category,content,revision,created_at,updated_at) VALUES(?,?,?,?,?,1,?,?)",
        article_id, user_id, data.title, data.category, data.content, stamp, stamp)
    return {"id": article_id}


@app.put("/api/articles/{article_id}")
async def update_article(article_id: str, data: ArticleInput, request: Request, user_id: str = Depends(require_user)):
    db = await ensure_schema(request)
    if not await first(db, "SELECT id FROM articles WHERE id=? AND owner_id=?", article_id, user_id):
        raise HTTPException(404, "文章不存在")
    await execute(db, """UPDATE articles SET title=?,category=?,content=?,revision=revision+1,updated_at=?
        WHERE id=? AND owner_id=?""", data.title, data.category, data.content, now(), article_id, user_id)
    return {"id": article_id}


@app.delete("/api/articles/{article_id}", status_code=204)
async def delete_article(article_id: str, request: Request, user_id: str = Depends(require_user)):
    db = await ensure_schema(request)
    if not await first(db, "SELECT id FROM articles WHERE id=? AND owner_id=?", article_id, user_id):
        raise HTTPException(404, "文章不存在")
    await execute(db, "DELETE FROM articles WHERE id=? AND owner_id=?", article_id, user_id)
    return Response(status_code=204)


class Default(WorkerEntrypoint):
    async def fetch(self, request):
        return await asgi.fetch(app, request.js_object, self.env)

