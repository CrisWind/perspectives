"""HTTP 接口。启动：uv run uvicorn app.main:create_app --factory --port 8000"""
from __future__ import annotations

import asyncio
import hashlib
import time
import json
import logging
import secrets
import httpx
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.exceptions import RequestValidationError
from fastapi.exception_handlers import request_validation_exception_handler
from fastapi.responses import JSONResponse, StreamingResponse
from pydantic import BaseModel, Field, field_validator

from . import engine, evolution, history, metrics
from .config import Settings
from .content import CATEGORIES
from .engine import Busy, Services
from .quality import similarity
from .user_models import UserModel
from .llm import KNOWN, LLMError
from .util import new_id, extract_json

log = logging.getLogger("perspectives.api")


class CustomPersonaIn(BaseModel):
    name: str = Field(min_length=1, max_length=12)
    framework: str = Field(max_length=40)
    mbti: str | None = Field(default=None, max_length=4)
    tagline: str = Field(default="", max_length=60)
    style: str = Field(default="", max_length=120)
    look: str = Field(default="", max_length=120)
    corpus_ids: list[str] = Field(default_factory=list, max_length=3)


class ModelConnectionIn(BaseModel):
    provider: str = Field(max_length=40)
    model: str = Field(min_length=1, max_length=160)
    api_key: str = Field(min_length=1, max_length=512, repr=False)


class SessionIn(BaseModel):
    use_personal_model: bool = False
    default_model_connection: str | None = Field(default=None, max_length=40)
    role_models: dict[str, str] = Field(default_factory=dict, max_length=20)
    dilemma: str = Field(default="", max_length=1500)
    leaning: str = Field(default="", max_length=300)
    reasons: list[str] = Field(default_factory=list, max_length=8)
    facts: list[str] = Field(default_factory=list, max_length=8)
    mbti: str | None = Field(default=None, max_length=4)
    user_id: str | None = Field(default=None, max_length=64)
    mode: str = "deep"
    preset_id: str | None = Field(default=None, max_length=64)
    options: dict = Field(default_factory=dict)
    custom_persona: CustomPersonaIn | None = None

    @field_validator("reasons", "facts")
    @classmethod
    def _short(cls, v: list[str]) -> list[str]:
        return [x[:300] for x in v]


class QuickIn(BaseModel):
    use_personal_model: bool = False
    default_model_connection: str | None = Field(default=None, max_length=40)
    role_models: dict[str, str] = Field(default_factory=dict, max_length=20)
    team: list[str] = Field(default_factory=list, max_length=4)
    sage: str | None = Field(default=None, max_length=40)
    preset_id: str
    mbti: str | None = Field(default=None, max_length=4)
    user_id: str | None = Field(default=None, max_length=64)
    custom_persona: CustomPersonaIn | None = None


class Answer(BaseModel):
    id: str
    answer: str = Field(max_length=400)


class ClarifyIn(BaseModel):
    answers: list[Answer] = Field(default_factory=list)
    reasons: list[str] | None = None


class InterjectIn(BaseModel):
    text: str = Field(max_length=400)
    reason_id: str | None = None
    claim_id: str | None = None


class FeedbackItem(BaseModel):
    claim_id: str
    label: str


class FeedbackIn(BaseModel):
    items: list[FeedbackItem] = Field(max_length=60)
    user_id: str | None = None


class SeedIn(BaseModel):
    category: str = Field(max_length=16)
    pattern: str = Field(min_length=6, max_length=120)
    framework_id: str | None = Field(default=None, max_length=32)


class EvaluateIn(BaseModel):
    preset_ids: list[str] | None = None


# 普通用户不能通过接口设置的选项（评测脚本直接调用引擎，不走接口）
PUBLIC_OPTIONS = ("quality_engine", "rounds", "team", "use_experience", "use_cache", "skip_questions", "sage")


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or Settings.from_env()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        svc = Services(settings)
        n = svc.store.interrupt_running()
        if n:
            log.warning("marked %d interrupted sessions as failed", n)
        app.state.svc = svc
        app.state.jobs = set()
        log.info("models: %s", svc.llm.info())
        yield
        await svc.shutdown()

    hits: dict[str, list[float]] = dict()

    app = FastAPI(title="Perspectives API", version="0.1.0", lifespan=lifespan)
    app.add_middleware(
        CORSMiddleware, allow_origins=settings.cors_origins, allow_methods=["*"], allow_headers=["*"],
        expose_headers=["*"],
    )

    def client_ip(request: Request) -> str:
        return request.client.host if request.client else "?"

    model_cookie = 'perspectives_model_owner'

    def owner_id(request: Request) -> str:
        token = request.cookies.get(model_cookie)
        return hashlib.sha256(token.encode()).hexdigest() if token else ''

    def protected_transport(request: Request) -> bool:
        return request.url.scheme == 'https' or (
            request.url.hostname in ('localhost', '127.0.0.1', '::1')
            and client_ip(request) in ('127.0.0.1', '::1', 'testclient')
        )

    def require_secure(request: Request) -> None:
        if not protected_transport(request):
            raise HTTPException(403, '请打开 HTTPS 页面或本机预览，再配置自带模型')

    @app.exception_handler(RequestValidationError)
    async def validation_error(request: Request, exc: RequestValidationError):
        if request.url.path.startswith('/api/history'):
            return JSONResponse({'detail': '请检查填写的内容和长度'}, status_code=422)
        if request.url.path.startswith('/api/model-connections'):
            return JSONResponse({'detail': '模型配置格式无效'}, status_code=422)
        return await request_validation_exception_handler(request, exc)

    @app.middleware("http")
    async def limit(request: Request, call_next):
        """按 IP 限制写请求的频率；读请求不限（前端要轮询）。"""
        path = request.url.path
        parts = path.strip('/').split('/')
        sid = parts[2] if len(parts) >= 3 and parts[:2] == ['api', 'sessions'] else None
        connection = None
        if sid:
            svc = request.app.state.svc
            connection = svc.model_binding(sid)
            if connection:
                binding = connection
                if not protected_transport(request) or not hmac_eq(owner_id(request), binding['owner']):
                    return JSONResponse({'detail': 'session not found'}, status_code=404)
                if request.method == 'POST' and parts[-1] != 'feedback':
                    routes = binding.get('connections', {'default': binding.get('revision')})
                    if any(not svc.model_vault.get(svc.model_vault.key(binding['owner'], key), revision)
                           for key, revision in routes.items()):
                        return JSONResponse({'detail': '自带模型连接已失效，请在设置中重新连接并创建新讨论'}, status_code=409)
        if request.method in ('POST', 'PUT', 'DELETE') and (
            path.startswith('/api/model-connections') or sid or path.rstrip('/') in ('/api/sessions', '/api/quick')
        ):
            origin = request.headers.get('origin')
            if origin and origin != f'{request.url.scheme}://{request.url.netloc}' and (
                path.startswith('/api/model-connections') or owner_id(request)
            ):
                return JSONResponse({'detail': '请从同一站点操作'}, status_code=403)
        if settings.rate_per_minute and request.method in ("POST", "PUT", "DELETE"):
            ip, now = client_ip(request), time.monotonic()
            recent = [t for t in hits.get(ip, []) if now - t < 60]
            if len(recent) >= settings.rate_per_minute:
                hits[ip] = recent
                return JSONResponse(status_code=429, content={"detail": "请求太频繁，请稍后再试"}, headers={"Retry-After": "30"})
            recent.append(now)
            hits[ip] = recent
            if len(hits) > 5000:  # 防止字典无限增长
                for k in [k for k, v in hits.items() if not v or now - v[-1] > 60]:
                    hits.pop(k, None)
        response = await call_next(request)
        if connection or path.startswith('/api/history'):
            response.headers['Cache-Control'] = 'no-store'
        return response

    @app.exception_handler(Busy)
    async def busy(_: Request, exc: Busy):
        return JSONResponse(status_code=429, content={"detail": "现在体验的人太多了，请稍等一会儿再试"}, headers={"Retry-After": "20"})

    def user_key(user_id: str) -> str:
        """X-User-Key 由服务端密钥和 user_id 算出，前端在创建会话时拿到后保存在本地。"""
        secret = settings.admin_token or settings.db_path
        return hashlib.sha256((secret + "|" + user_id).encode()).hexdigest()[:32]

    def hmac_eq(a: str, b: str) -> bool:
        import hmac
        return hmac.compare_digest(a.encode(), b.encode())

    def svc_of(request: Request) -> Services:
        return request.app.state.svc

    def admin(x_admin_token: str | None = Header(default=None)) -> None:
        if settings.admin_token and x_admin_token != settings.admin_token:
            raise HTTPException(403, "admin token required")

    def session_or_404(svc: Services, sid: str) -> dict:
        s = svc.store.get_session(sid)
        if not s:
            raise HTTPException(404, "session not found")
        return s

    @app.exception_handler(ValueError)
    async def bad_request(_: Request, exc: ValueError):
        return JSONResponse(status_code=400, content={"detail": str(exc)})

    def view(svc: Services, s: dict) -> dict:
        sid = s["id"]
        return {
            **{k: v for k, v in s.items() if k != "options"},
            "running": svc.running(sid),
            "last_seq": svc.store.last_seq(sid),
            "claims": svc.store.claims(sid),
            "utterances": svc.store.utterances(sid),
            "stances": svc.store.stances(sid),
            "feedback": svc.store.feedback(sid),
            "user_key": user_key(s["user_id"]) if s.get("user_id") else None,
        }

    # ---------- 基础信息 ----------
    @app.get("/api/health")
    def health(svc: Services = Depends(svc_of)):
        return {"ok": True, "mock": svc.llm.mock, "content_version": svc.content.version}

    async def probe(model: UserModel):
        endpoint = model.endpoint()
        try:
            async with httpx.AsyncClient(timeout=15, follow_redirects=False, trust_env=False) as client:
                response = await client.post(endpoint, headers={'Authorization': 'Bearer ' + model.api_key}, json={
                    'model': model.model, 'messages': [{'role': 'user', 'content': 'Return only JSON: {"ok":true}'}], 'max_tokens': 128,
                })
            valid = response.status_code == 200 and extract_json(response.json()['choices'][0]['message']['content']).get('ok') is True
            return {'ok': valid, 'status_code': response.status_code}
        except httpx.HTTPError:
            return {'ok': False, 'status_code': None, 'detail': '连接失败，请检查服务商和网络'}
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            return {'ok': False, 'status_code': 200, 'detail': '模型未返回应用需要的 JSON 格式'}

    @app.post('/api/model-connections/test')
    async def test_model_connection(body: ModelConnectionIn, request: Request):
        require_secure(request)
        return await probe(UserModel(body.provider, body.model.strip(), body.api_key))

    @app.get('/api/model-connections')
    def model_connection(request: Request, svc: Services = Depends(svc_of)):
        saved = svc.model_vault.connections(owner_id(request)) if protected_transport(request) and owner_id(request) else {}
        connections = [{'id': key, 'provider': item[1].provider, 'model': item[1].model} for key, item in saved.items()]
        return JSONResponse({
            'available': protected_transport(request),
            'providers': [{'id': key, 'suggested_model': model} for key, (_, model) in KNOWN.items()],
            'connection': next(iter(connections), None),
            'connections': connections,
            'platform_models': [
                {'id': key, 'model': svc.llm.providers[key].model if key in svc.llm.providers else '本地模拟'}
                for key in svc.llm.persona_pool
            ],
        }, headers={'Cache-Control': 'no-store'})

    @app.put('/api/model-connections')
    async def save_model_connection(body: ModelConnectionIn, request: Request, add: bool = False, svc: Services = Depends(svc_of)):
        require_secure(request)
        model = UserModel(body.provider, body.model.strip(), body.api_key)
        result = await probe(model)
        if not result['ok']:
            raise HTTPException(400, result.get('detail') or '模型验证失败，请检查密钥、模型和额度')
        token = request.cookies.get(model_cookie) or secrets.token_urlsafe(32)
        owner = hashlib.sha256(token.encode()).hexdigest()
        if add and len(svc.model_vault.connections(owner)) >= 12:
            raise HTTPException(409, '最多保存 12 个个人模型连接')
        connection_id = secrets.token_hex(8) if add else 'default'
        key = svc.model_vault.key(owner, connection_id)
        revision = svc.model_vault.put(key, model)
        asyncio.get_running_loop().call_later(svc.model_vault.ttl_seconds, svc.model_vault.discard, key, revision)
        response = JSONResponse({'id': connection_id, 'provider': model.provider, 'model': model.model}, headers={'Cache-Control': 'no-store'})
        response.set_cookie(model_cookie, token, httponly=True, samesite='strict',
                            secure=request.url.scheme == 'https', max_age=86400 * 30)
        return response

    @app.delete('/api/model-connections')
    def remove_model_connection(request: Request, connection_id: str = Query('default', max_length=40), svc: Services = Depends(svc_of)):
        require_secure(request)
        owner = owner_id(request)
        if owner and connection_id in svc.model_vault.connections(owner):
            svc.model_vault.discard(svc.model_vault.key(owner, connection_id))
        return {'ok': True}

    async def create_discussion(svc: Services, request: Request, req: dict):
        use_personal = req.pop('use_personal_model', False)
        default = (req.pop('default_model_connection', None) or 'default') if use_personal else None
        choices = req.pop('role_models', {})
        options = req.setdefault('options', {})
        allowed_roles = {key for key in (options.get('team') or []) if isinstance(key, str) and key in svc.content.personas} if choices else set()
        if choices and isinstance(options.get('sage'), str) and options['sage'] in svc.content.sages:
            allowed_roles.add(options['sage'])
        if req.get('custom_persona'):
            allowed_roles.add('custom')
        if set(choices) - allowed_roles:
            raise HTTPException(400, '请只为已入座的角色选择模型')
        personal_ids = {default} if default else set()
        for route in choices.values():
            source, _, model_id = route.partition(':')
            if source == 'personal' and model_id:
                personal_ids.add(model_id)
            elif source != 'platform' or model_id not in [*svc.llm.persona_pool, 'auto']:
                raise HTTPException(400, '所选模型不可用')
        if choices:
            options['role_models'] = choices
        if not personal_ids:
            return await engine.create_session(svc, req)
        require_secure(request)
        owner = owner_id(request)
        active = svc.model_vault.connections(owner) if owner else {}
        if personal_ids - active.keys():
            raise HTTPException(409, '请在设置中连接自己的模型')
        sid = new_id('s_', 20)
        req.update(_sid=sid, user_id=None)
        svc.pending_models[sid] = {
            'owner': owner, 'default': default,
            'connections': {key: active[key][0] for key in personal_ids},
        }
        try:
            return await engine.create_session(svc, req)
        except LLMError:
            raise HTTPException(502, '自带模型调用失败，请检查模型和额度') from None
        finally:
            svc.pending_models.pop(sid, None)

    @app.get("/api/personas")
    def personas(svc: Services = Depends(svc_of)):
        return {"personas": [svc.content.public_persona(p) for p in svc.content.personas.values()],
                "sages": [svc.content.public_persona(p) for p in svc.content.sages.values()],
                "frameworks": list(svc.content.frameworks.values())}

    @app.get("/api/presets")
    def presets(svc: Services = Depends(svc_of)):
        return {"presets": list(svc.content.presets.values()), "categories": CATEGORIES}

    # ---------- 会话 ----------
    @app.post("/api/sessions")
    async def create(body: SessionIn, request: Request, svc: Services = Depends(svc_of)):
        req = body.model_dump()
        if req["mode"] not in ("quick", "deep"):
            raise ValueError("mode must be quick or deep")
        req["options"] = {k: v for k, v in req["options"].items() if k in PUBLIC_OPTIONS}
        s = await create_discussion(svc, request, req)
        return view(svc, s)

    @app.post("/api/quick")
    async def quick(body: QuickIn, request: Request, svc: Services = Depends(svc_of)):
        """快速模式一步到位：选预设题和 MBTI，直接开始。"""
        req = body.model_dump()
        req['options'] = {'team': req.pop('team'), 'sage': req.pop('sage')}
        s = await create_discussion(svc, request, {"mode": "quick", **req})
        engine.start(svc, s["id"])
        return view(svc, svc.store.get_session(s["id"]))

    @app.get("/api/sessions/{sid}")
    def get_session(sid: str, svc: Services = Depends(svc_of)):
        return view(svc, session_or_404(svc, sid))

    @app.post("/api/sessions/{sid}/clarify")
    async def clarify(sid: str, body: ClarifyIn, svc: Services = Depends(svc_of)):
        session_or_404(svc, sid)
        s = await engine.answer_clarify(svc, sid, [a.model_dump() for a in body.answers], body.reasons)
        return view(svc, s)

    @app.post("/api/sessions/{sid}/start")
    async def start(sid: str, svc: Services = Depends(svc_of)):
        session_or_404(svc, sid)
        engine.start(svc, sid)
        return {"ok": True, "status": "running"}

    @app.get("/api/sessions/{sid}/events")
    async def events(
        sid: str,
        request: Request,
        after: int = Query(0, ge=0),
        format: str = Query("sse"),
        last_event_id: str | None = Header(default=None),
        svc: Services = Depends(svc_of),
    ):
        """事件流（SSE）。断线重连时带上 after=已收到的最大 seq（或标准的 Last-Event-ID）。

        format=json 时一次性返回 after 之后的事件，给不方便用 SSE 的客户端轮询。
        """
        session_or_404(svc, sid)
        if last_event_id and last_event_id.isdigit():
            after = max(after, int(last_event_id))
        if format == "json":
            s = svc.store.get_session(sid)
            return {"events": svc.store.events(sid, after), "status": s["status"], "running": svc.running(sid)}

        async def stream():
            seq = after
            idle = 0.0
            yield "retry: 2000\n\n"
            while True:
                batch = svc.store.events(sid, seq)
                for ev in batch:
                    seq = ev["seq"]
                    payload = json.dumps({"seq": seq, "ts": ev["ts"], **ev["data"]}, ensure_ascii=False)
                    yield f"id: {seq}\nevent: {ev['type']}\ndata: {payload}\n\n"
                if batch:
                    idle = 0.0
                    continue
                s = svc.store.get_session(sid)
                finished = s["status"] in ("completed", "failed") and not svc.running(sid)
                if finished or idle > 900 or await request.is_disconnected():
                    break
                await svc.wait(sid, 10)
                if svc.store.last_seq(sid) == seq:
                    idle += 10
                    yield ": ping\n\n"

        return StreamingResponse(stream(), media_type="text/event-stream", headers={
            "Cache-Control": "no-cache", "X-Accel-Buffering": "no", "Connection": "keep-alive",
        })

    @app.post("/api/sessions/{sid}/interject")
    async def interject(sid: str, body: InterjectIn, svc: Services = Depends(svc_of)):
        session_or_404(svc, sid)
        return await engine.interject(svc, sid, body.text, body.reason_id, body.claim_id)

    @app.post("/api/sessions/{sid}/feedback")
    async def feedback(sid: str, body: FeedbackIn, svc: Services = Depends(svc_of)):
        session_or_404(svc, sid)
        return await evolution.apply_feedback(svc, sid, [i.model_dump() for i in body.items], body.user_id)

    @app.post("/api/sessions/{sid}/card")
    async def card(sid: str, svc: Services = Depends(svc_of)):
        session_or_404(svc, sid)
        return {"card": await engine.regenerate_card(svc, sid)}

    @app.get("/api/sessions/{sid}/metrics")
    def session_metrics(sid: str, svc: Services = Depends(svc_of)):
        session_or_404(svc, sid)
        return metrics.session_metrics(svc.store, sid)

    # ---------- 进化 ----------
    @app.get("/api/users/{user_id}/profile")
    def profile(user_id: str, x_user_key: str | None = Header(default=None), svc: Services = Depends(svc_of)):
        """个人档案。user_id 是前端生成的随机串，档案里有用户过去的决定，所以必须带请求头 X-User-Key。"""
        row = svc.store.get_profile(user_id)
        if row and (not x_user_key or not hmac_eq(x_user_key, user_key(user_id))):
            raise HTTPException(403, "需要 X-User-Key")
        return {"user_id": user_id, "mbti": (row or dict()).get("mbti"),
                "profile": evolution.load_profile(svc.store, user_id)}

    @app.get("/api/experiences")
    def experiences(category: str | None = None, limit: int = Query(50, le=200), svc: Services = Depends(svc_of)):
        return {"experiences": svc.store.experiences(category, limit)}

    @app.post("/api/experiences/seed", dependencies=[Depends(admin)])
    def add_seed(body: SeedIn, svc: Services = Depends(svc_of)):
        """录入团队整理的种子经验（访谈得来的、官方资料里总结的）。来源标记为 seed，可直接被角色使用。"""
        if body.category not in ("study", "job", "switch", "city", "other"):
            raise ValueError("category 必须是 study/job/switch/city/other 之一")
        if body.framework_id and body.framework_id not in svc.content.frameworks:
            raise ValueError("unknown framework_id")
        if any(similarity(e["pattern"], body.pattern) >= 0.6 for e in svc.store.experiences(body.category)):
            raise ValueError("库里已经有很相近的经验")
        exp_id = svc.store.add_experience(category=body.category, framework_id=body.framework_id, pattern=body.pattern, source="seed", wins=2)
        svc.store.log_evolution("group", "seeded", f"录入种子经验：{body.pattern}", {"experience_id": exp_id})
        return {"id": exp_id}

    @app.get("/api/evolution/log")
    def evolution_log(limit: int = Query(50, le=200), svc: Services = Depends(svc_of)):
        return {"log": svc.store.evolution_log(limit)}

    @app.get("/api/evolution/versions")
    def versions(persona_id: str | None = None, svc: Services = Depends(svc_of)):
        return {"versions": svc.store.prompt_versions(persona_id)}

    @app.post("/api/evolution/personas/{persona_id}/propose", dependencies=[Depends(admin)])
    async def propose(persona_id: str, svc: Services = Depends(svc_of)):
        if persona_id not in svc.content.personas:
            raise HTTPException(404, "persona not found")
        return await evolution.propose_patch(svc, persona_id)

    @app.post("/api/evolution/versions/{version_id}/evaluate", dependencies=[Depends(admin)])
    async def evaluate(version_id: int, body: EvaluateIn, request: Request, svc: Services = Depends(svc_of)):
        """门槛评测要跑好几场辩论，放后台执行；结果看 /api/evolution/versions 和 /api/evolution/log。"""
        v = svc.store.get_prompt_version(version_id)
        if not v or v["status"] != "candidate":
            raise ValueError("只能评测候选版本")
        svc.store.set_prompt_status(version_id, "candidate")
        job = asyncio.create_task(evolution.evaluate_patch(svc, version_id, body.preset_ids))
        jobs = request.app.state.jobs
        jobs.add(job)

        def _done(t: asyncio.Task) -> None:
            jobs.discard(t)
            if not t.cancelled() and t.exception():
                log.error("patch evaluation failed: %r", t.exception())

        job.add_done_callback(_done)
        return {"started": True, "version_id": version_id}

    @app.post("/api/evolution/personas/{persona_id}/rollback", dependencies=[Depends(admin)])
    def rollback(persona_id: str, svc: Services = Depends(svc_of)):
        if persona_id not in svc.content.personas:
            raise HTTPException(404, "persona not found")
        return evolution.rollback(svc, persona_id)

    # ---------- 大屏 ----------
    @app.get("/api/stats")
    def stats(svc: Services = Depends(svc_of)):
        return {"stats": svc.store.stats(), "llm": svc.store.llm_usage(),
                "recent_evolution": svc.store.evolution_log(10),
                "top_experiences": svc.store.experiences(None, 5)}

    app.include_router(history.router(svc_of, require_secure))
    return app
