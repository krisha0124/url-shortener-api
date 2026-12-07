import hashlib
import hmac
import logging
import secrets
from contextlib import asynccontextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import Depends, FastAPI, Header, HTTPException, Request, Response, status
from fastapi.responses import FileResponse, JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from redis.asyncio import Redis
from sqlalchemy import desc, func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.cache import CachedLink, LinkCache
from app.clicks import ClickEvent, ClickLogger
from app.codes import is_valid_alias, random_code
from app.config import Settings, get_settings
from app.db import Click, Link, create_schema, make_engine, make_sessionmaker
from app.ratelimit import TokenBucketLimiter
from app.schemas import DailyClicks, LinkCreate, LinkCreated, LinkOut, LinkStats, ReferrerCount

log = logging.getLogger("shortener")


@asynccontextmanager
async def lifespan(app: FastAPI):
    settings = app.dependency_overrides.get(get_settings, get_settings)()
    if not hasattr(app.state, "engine"):
        app.state.engine = make_engine(settings.database_url)
    if not hasattr(app.state, "redis"):
        app.state.redis = Redis.from_url(settings.redis_url, decode_responses=True,
                                         socket_timeout=0.5, socket_connect_timeout=0.5)
    await create_schema(app.state.engine)
    app.state.sessionmaker = make_sessionmaker(app.state.engine)
    app.state.cache = LinkCache(app.state.redis, settings.cache_ttl_seconds,
                                settings.negative_cache_ttl_seconds, settings.cache_enabled)
    app.state.limiter = TokenBucketLimiter(app.state.redis, settings.rate_limit_enabled)
    app.state.clicks = ClickLogger(app.state.sessionmaker, settings.click_batch_size,
                                   settings.click_flush_interval_ms / 1000, settings.click_queue_max)
    app.state.clicks.start()
    yield
    await app.state.clicks.stop()
    await app.state.engine.dispose()


app = FastAPI(title="URL Shortener", version="1.0.0", lifespan=lifespan)

# Dashboard. Registered before the catch-all /{code} redirect; "static" is also a reserved alias.
STATIC_DIR = Path(__file__).parent / "static"
app.mount("/static", StaticFiles(directory=STATIC_DIR), name="static")


@app.get("/", include_in_schema=False)
async def ui() -> FileResponse:
    return FileResponse(STATIC_DIR / "index.html")


# ---------------------------------------------------------------- helpers

async def get_session(request: Request):
    async with request.app.state.sessionmaker() as session:
        yield session


def client_id(request: Request, settings: Settings) -> str:
    if settings.trust_forwarded_for:
        fwd = request.headers.get("x-forwarded-for")
        if fwd:
            return fwd.split(",")[0].strip()
    return request.client.host if request.client else "unknown"


async def enforce_rate_limit(request: Request, response: Response | None, bucket: str,
                             capacity: int, rate: float, settings: Settings) -> None:
    decision = await request.app.state.limiter.hit(bucket, client_id(request, settings), capacity, rate)
    headers = {"X-RateLimit-Limit": str(decision.limit), "X-RateLimit-Remaining": str(decision.remaining)}
    if not decision.allowed:
        retry = max(1, int(decision.retry_after + 0.999))
        raise HTTPException(status.HTTP_429_TOO_MANY_REQUESTS, "rate limit exceeded",
                            headers=headers | {"Retry-After": str(retry)})
    if response is not None:
        response.headers.update(headers)


def _utc(dt: datetime | None) -> datetime | None:
    if dt is None:
        return None
    return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt.astimezone(timezone.utc)


def _hash(value: str) -> str:
    return hashlib.sha256(value.encode()).hexdigest()


def _to_out(link: Link, settings: Settings) -> dict:
    return dict(code=link.code, short_url=f"{settings.base_url.rstrip('/')}/{link.code}",
                target_url=link.target_url, is_custom=link.is_custom, created_at=_utc(link.created_at),
                expires_at=_utc(link.expires_at), click_count=link.click_count)


async def _get_link(session: AsyncSession, code: str) -> Link:
    link = (await session.execute(select(Link).where(Link.code == code))).scalar_one_or_none()
    if link is None:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "link not found")
    return link


# ---------------------------------------------------------------- API

@app.get("/health")
async def health(request: Request) -> dict:
    redis_ok = True
    try:
        await request.app.state.redis.ping()
    except Exception:
        redis_ok = False
    clicks: ClickLogger = request.app.state.clicks
    return {"status": "ok", "redis": redis_ok, "clicks_written": clicks.written, "clicks_dropped": clicks.dropped}


@app.post("/api/links", response_model=LinkCreated, status_code=status.HTTP_201_CREATED)
async def create_link(body: LinkCreate, request: Request, response: Response,
                      session: AsyncSession = Depends(get_session),
                      settings: Settings = Depends(get_settings)) -> LinkCreated:
    await enforce_rate_limit(request, response, "create", settings.create_bucket_capacity,
                             settings.create_bucket_rate, settings)

    target = str(body.url)
    if len(target) > settings.max_url_length:
        raise HTTPException(422, "URL too long")
    if urlsplit(target).hostname == urlsplit(settings.base_url).hostname:
        raise HTTPException(422, "cannot shorten links to this service")

    now = datetime.now(timezone.utc)
    expires_at = _utc(body.expires_at)
    if body.expires_in_seconds is not None:
        expires_at = now + timedelta(seconds=body.expires_in_seconds)
    if expires_at is not None and expires_at <= now:
        raise HTTPException(422, "expires_at must be in the future")

    delete_token = secrets.token_urlsafe(24)
    if body.custom_alias is not None:
        if not is_valid_alias(body.custom_alias):
            raise HTTPException(422,
                                "alias must be 3-32 characters of A-Z a-z 0-9 _ - and not a reserved word")
        candidates = [body.custom_alias]
    else:
        candidates = [random_code(settings.code_length) for _ in range(settings.max_code_attempts)]

    link = None
    for code in candidates:
        link = Link(code=code, target_url=target, is_custom=body.custom_alias is not None,
                    expires_at=expires_at, click_count=0, delete_token_hash=_hash(delete_token))
        session.add(link)
        try:
            await session.commit()
            break
        except IntegrityError:
            await session.rollback()
            link = None
            log.info("short code collision on %r", code)
    if link is None:
        if body.custom_alias is not None:
            raise HTTPException(status.HTTP_409_CONFLICT, "alias already in use")
        raise HTTPException(status.HTTP_503_SERVICE_UNAVAILABLE, "could not allocate a unique code, retry")

    await session.refresh(link)
    # Write-through: also overwrites any negative-cache entry for a just-claimed alias.
    await request.app.state.cache.set(link.code, CachedLink(link.id, link.target_url, _utc(link.expires_at)))
    return LinkCreated(**_to_out(link, settings), delete_token=delete_token)


@app.get("/api/links/{code}", response_model=LinkOut)
async def get_link(code: str, session: AsyncSession = Depends(get_session),
                   settings: Settings = Depends(get_settings)) -> LinkOut:
    return LinkOut(**_to_out(await _get_link(session, code), settings))


@app.get("/api/links/{code}/stats", response_model=LinkStats)
async def link_stats(code: str, session: AsyncSession = Depends(get_session)) -> LinkStats:
    link = await _get_link(session, code)
    since = datetime.now(timezone.utc) - timedelta(days=30)
    day = func.date(Click.clicked_at)
    daily = (await session.execute(
        select(day, func.count()).where(Click.link_id == link.id, Click.clicked_at >= since)
        .group_by(day).order_by(day)
    )).all()
    refs = (await session.execute(
        select(Click.referrer, func.count().label("n")).where(Click.link_id == link.id, Click.referrer.is_not(None))
        .group_by(Click.referrer).order_by(desc("n")).limit(5)
    )).all()
    return LinkStats(
        code=link.code, total_clicks=link.click_count,
        last_30_days=[DailyClicks(date=str(d), clicks=n) for d, n in daily],
        top_referrers=[ReferrerCount(referrer=r, clicks=n) for r, n in refs],
    )


@app.delete("/api/links/{code}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_link(code: str, request: Request,
                      x_delete_token: str = Header(..., description="token returned when the link was created"),
                      session: AsyncSession = Depends(get_session)) -> Response:
    link = await _get_link(session, code)
    if not hmac.compare_digest(link.delete_token_hash, _hash(x_delete_token)):
        raise HTTPException(status.HTTP_403_FORBIDDEN, "invalid delete token")
    await session.delete(link)
    await session.commit()
    await request.app.state.cache.delete(code)
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# ---------------------------------------------------------------- redirect

@app.get("/{code}", include_in_schema=True, response_class=RedirectResponse, status_code=302,
         responses={404: {"description": "unknown code"}, 410: {"description": "link expired"}})
async def redirect(code: str, request: Request, settings: Settings = Depends(get_settings)):
    await enforce_rate_limit(request, None, "redirect", settings.redirect_bucket_capacity,
                             settings.redirect_bucket_rate, settings)
    cache: LinkCache = request.app.state.cache
    cached = await cache.get(code)
    cache_status = "HIT"
    if cached is False:
        raise HTTPException(status.HTTP_404_NOT_FOUND, "link not found", headers={"X-Cache": "HIT"})
    if cached is None:
        cache_status = "MISS"
        async with request.app.state.sessionmaker() as session:
            link = (await session.execute(select(Link).where(Link.code == code))).scalar_one_or_none()
        if link is None:
            await cache.set_missing(code)
            raise HTTPException(status.HTTP_404_NOT_FOUND, "link not found", headers={"X-Cache": "MISS"})
        cached = CachedLink(link.id, link.target_url, _utc(link.expires_at))
        if not cached.is_expired():
            await cache.set(code, cached)

    if cached.is_expired():
        return JSONResponse({"detail": "link expired"}, status_code=status.HTTP_410_GONE,
                            headers={"X-Cache": cache_status})

    request.app.state.clicks.log(ClickEvent(
        link_id=cached.id,
        clicked_at=datetime.now(timezone.utc),
        referrer=(request.headers.get("referer") or None) and request.headers["referer"][:512],
        user_agent=(request.headers.get("user-agent") or "")[:512] or None,
        ip_hash=_hash(settings.ip_hash_salt + client_id(request, settings)),
    ))
    return RedirectResponse(cached.target_url, status_code=status.HTTP_302_FOUND,
                            headers={"X-Cache": cache_status, "Cache-Control": "private, max-age=0"})
