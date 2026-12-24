from datetime import datetime, timezone
from uuid import uuid4

from fastapi import FastAPI, HTTPException, Request, Response
from pydantic import BaseModel, Field
from workers import WorkerEntrypoint, asgi

app = FastAPI(title="拾页 Wiki API", docs_url=None, redoc_url=None)
_schema_ready = False


def now():
    return datetime.now(timezone.utc).isoformat()


def native(value):
    return value.to_py() if hasattr(value, "to_py") else value


def database(request: Request):
    return request.scope["env"].DB


async def ensure_schema(request: Request):
    global _schema_ready
    db = database(request)
    if not _schema_ready:
        await execute(db, """CREATE TABLE IF NOT EXISTS articles (
            id TEXT PRIMARY KEY,
            title TEXT NOT NULL,
            category TEXT NOT NULL,
            content TEXT NOT NULL,
            revision INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        )""")
        await execute(db, "CREATE INDEX IF NOT EXISTS articles_updated ON articles(updated_at DESC)")
        _schema_ready = True
    return db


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


class ArticleInput(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    category: str = Field(min_length=1, max_length=40)
    content: str = Field(min_length=1, max_length=200000)


@app.get("/api/health")
async def health(request: Request):
    await first(await ensure_schema(request), "SELECT 1 AS ok")
    return {"status": "ok", "database": "connected"}


@app.get("/api/articles")
async def list_articles(request: Request, q: str = "", category: str = ""):
    db = await ensure_schema(request)
    pattern = "%" + q + "%"
    return await rows(db, """SELECT id,title,category,revision,created_at,updated_at,
        substr(content,1,240) AS excerpt FROM articles
        WHERE (? = '' OR title LIKE ? OR content LIKE ? OR category LIKE ?)
        AND (? = '' OR category = ?) ORDER BY updated_at DESC LIMIT 500""",
        q, pattern, pattern, pattern, category, category)


@app.get("/api/articles/{article_id}")
async def get_article(article_id: str, request: Request):
    article = await first(await ensure_schema(request), "SELECT * FROM articles WHERE id = ?", article_id)
    if not article:
        raise HTTPException(404, "文章不存在")
    return article


@app.post("/api/articles", status_code=201)
async def create_article(data: ArticleInput, request: Request):
    article_id, stamp = str(uuid4()), now()
    await execute(await ensure_schema(request),
        "INSERT INTO articles(id,title,category,content,revision,created_at,updated_at) VALUES(?,?,?,?,1,?,?)",
        article_id, data.title, data.category, data.content, stamp, stamp)
    return {"id": article_id}


@app.put("/api/articles/{article_id}")
async def update_article(article_id: str, data: ArticleInput, request: Request):
    db = await ensure_schema(request)
    if not await first(db, "SELECT id FROM articles WHERE id=?", article_id):
        raise HTTPException(404, "文章不存在")
    await execute(db, "UPDATE articles SET title=?,category=?,content=?,revision=revision+1,updated_at=? WHERE id=?",
        data.title, data.category, data.content, now(), article_id)
    return {"id": article_id}


@app.delete("/api/articles/{article_id}", status_code=204)
async def delete_article(article_id: str, request: Request):
    db = await ensure_schema(request)
    if not await first(db, "SELECT id FROM articles WHERE id=?", article_id):
        raise HTTPException(404, "文章不存在")
    await execute(db, "DELETE FROM articles WHERE id=?", article_id)
    return Response(status_code=204)


class Default(WorkerEntrypoint):
    async def fetch(self, request):
        return await asgi.fetch(app, request.js_object, self.env)

