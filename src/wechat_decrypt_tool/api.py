"""xwechat FastAPI Web服务器"""

import asyncio
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
import mimetypes
import os
from pathlib import Path
import sys
import threading
from typing import Callable

import anyio
from fastapi import APIRouter, FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.requests import Request
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.responses import FileResponse, JSONResponse
from starlette.staticfiles import StaticFiles

from .native_send.errors import WeChatBridgeError

from .logging_config import setup_logging, get_logger, install_sensitive_query_log_filter

# 初始化日志系统
setup_logging()
logger = get_logger(__name__)
request_logger = get_logger("wechat_decrypt_tool.request")

from . import __version__ as APP_VERSION
from .access_control import AccessControlMiddleware, LOCAL_CORS_ORIGIN_REGEX
from .app_lock_access import AppLockAccessMiddleware
from .credential_vault import CredentialVaultLockedError
from .app_paths import get_output_dir
from .output_profile_lock import hold_output_profile
from .path_fix import PathFixRoute
from .perf_trace import ChatRequestPerfMiddleware
from .request_logging import log_server_errors_middleware
from .runtime_settings import RuntimeSettingsError
from .snapshot_registry import SnapshotReadMiddleware, SnapshotRegistryError

# Tier 1 (eager): health probe, app-lock boundary, and core chat reading routes.
from .routers.app_lock import router as _app_lock_router
from .routers.chat import router as _chat_router
from .routers.chat_contacts import router as _chat_contacts_router
from .routers.health import router as _health_router

_desktop_child = os.environ.get('WECHAT_TOOL_DESKTOP_PARENT_PID') is not None


def __getattr__(name: str):
    if name == "SNAPSHOT_REFRESH":
        from .snapshot_refresh import SNAPSHOT_REFRESH as service

        globals()["SNAPSHOT_REFRESH"] = service
        return service
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


@asynccontextmanager
async def _running_services():
    from .ai.lifecycle import start_services, stop_services
    from .chat_export_schedule import ChatExportScheduleService, set_chat_export_schedule_service
    from .chat_export_service import CHAT_EXPORT_MANAGER
    from .native_send.scheduler import ScheduledSendService
    from .native_send.service import get_native_send_service

    snapshot_refresh = globals().get("SNAPSHOT_REFRESH")
    if snapshot_refresh is None:
        snapshot_refresh = __getattr__("SNAPSHOT_REFRESH")
    native_service = get_native_send_service()
    async with AsyncExitStack() as shutdown:
        # Run every cleanup in reverse registration order, including on partial startup.
        shutdown.push_async_callback(stop_services)
        shutdown.push_async_callback(asyncio.to_thread, snapshot_refresh.shutdown)
        shutdown.push_async_callback(asyncio.to_thread, CHAT_EXPORT_MANAGER.shutdown_queue)
        shutdown.push_async_callback(native_service.shutdown)
        await asyncio.to_thread(native_service.recover_startup)
        await start_services()
        CHAT_EXPORT_MANAGER.open_queue()
        # Start scheduled incremental export ONLY after open_queue(), and stop new admissions
        # BEFORE shutdown_queue() via AsyncExitStack LIFO cleanup order.
        export_scheduler = await asyncio.to_thread(
            ChatExportScheduleService,
            export_manager=CHAT_EXPORT_MANAGER,
            desktop_approved=lambda: not _desktop_child or app.state.desktop_app_lock_approved,
        )
        set_chat_export_schedule_service(export_scheduler)
        shutdown.callback(set_chat_export_schedule_service, None)
        shutdown.push_async_callback(export_scheduler.stop)
        await export_scheduler.start()
        # Recover the native ledger first; drain the scheduler before closing the shared sender.
        scheduled = await asyncio.to_thread(
            ScheduledSendService, send_service=native_service,
            desktop_approved=lambda: not _desktop_child or app.state.desktop_app_lock_approved,
        )
        shutdown.push_async_callback(scheduled.stop)
        await scheduled.start()
        yield scheduled


@asynccontextmanager
async def _lifespan(application: FastAPI):
    with hold_output_profile(get_output_dir()):
        async with _service_lifespan(application):
            yield


@asynccontextmanager
async def _service_lifespan(application: FastAPI):
    if not _desktop_child:
        async with _running_services() as scheduled:
            application.state.scheduled_sends = scheduled
            yield
        return

    startup = ready = None
    stopping = asyncio.Event()

    async def run_services():
        try:
            async with _running_services() as scheduled:
                application.state.scheduled_sends = scheduled
                ready.set_result(None)
                await stopping.wait()
        except Exception as error:
            if ready.done():
                raise
            ready.set_result(error)

    async def start_desktop_services():
        nonlocal startup, ready
        if startup is None:
            application.state.desktop_services_requested = True
            ready = asyncio.get_running_loop().create_future()
            startup = asyncio.create_task(run_services())
        error = await asyncio.shield(ready)
        if error is not None:
            raise error

    application.state.desktop_app_lock_approved = False
    application.state.desktop_app_lock_draining = False
    application.state.desktop_services_requested = False
    application.state.start_desktop_services = start_desktop_services
    try:
        yield
    finally:
        application.state.desktop_app_lock_approved = False
        if startup is not None:
            stopping.set()
            await startup


_OPENAPI_DOC_PATHS = frozenset({"/openapi.json", "/docs", "/redoc", "/docs/oauth2-redirect"})


def _normalize_route_path(path: str, root_path: str = "") -> str:
    raw = str(path or "")
    root = str(root_path or "")
    if root and (raw == root or raw.startswith(root + "/")):
        raw = raw[len(root):] or "/"
    return "/" + "/".join(part for part in raw.split("/") if part)


def _prefix_matches(path: str, prefix: str) -> bool:
    return path == prefix or path.startswith(prefix + "/")


@dataclass
class _LazyRouterSpec:
    name: str
    prefixes: tuple[str, ...]
    loader: Callable[[], APIRouter]
    include_prefix: str = ""
    include_tags: tuple[str, ...] = ()
    loaded: bool = False


# Static `from .routers.<name> import router` inside each loader ensures PyInstaller's
# ModuleGraph discovers every secondary router and its transitive dependencies while
# deferring runtime import cost until a matching endpoint or OpenAPI schema is requested.
def _load_ai_agent_router() -> APIRouter:
    from .routers.ai_agent import router
    return router


def _load_auto_reply_router() -> APIRouter:
    from .routers.auto_reply import router
    return router


def _load_ai_insights_router() -> APIRouter:
    from .routers.ai_insights import router
    return router


def _load_ai_knowledge_router() -> APIRouter:
    from .routers.ai_knowledge import router
    return router


def _load_ai_referrals_router() -> APIRouter:
    from .routers.ai_referrals import router
    return router


def _load_local_search_router() -> APIRouter:
    from .routers.local_search import router
    return router


def _load_local_acceleration_router() -> APIRouter:
    from .routers.local_acceleration import router
    return router


def _load_ai_router() -> APIRouter:
    from .routers.ai import router
    return router


def _load_library_router() -> APIRouter:
    from .routers.library import router
    return router


def _load_unified_search_router() -> APIRouter:
    from .routers.unified_search import router
    return router


def _load_data_backup_router() -> APIRouter:
    from .routers.data_backup import router
    return router


def _load_matters_router() -> APIRouter:
    from .routers.matters import router
    return router


def _load_time_machine_router() -> APIRouter:
    from .routers.time_machine import router
    return router


def _load_attachments_router() -> APIRouter:
    from .routers.attachments import router
    return router


def _load_storage_router() -> APIRouter:
    from .routers.storage import router
    return router


def _load_admin_router() -> APIRouter:
    from .routers.admin import router
    return router


def _load_account_archive_export_router() -> APIRouter:
    from .routers.account_archive_export import router
    return router


def _load_wechat_detection_router() -> APIRouter:
    from .routers.wechat_detection import router
    return router


def _load_import_decrypted_router() -> APIRouter:
    from .routers.import_decrypted import router
    return router


def _load_snapshot_refresh_router() -> APIRouter:
    from .routers.snapshot_refresh import router
    return router


def _load_decrypt_router() -> APIRouter:
    from .routers.decrypt import router
    return router


def _load_keys_router() -> APIRouter:
    from .routers.keys import router
    return router


def _load_media_router() -> APIRouter:
    from .routers.media import router
    return router


def _load_mcp_router() -> APIRouter:
    from .routers.mcp import router
    return router


def _load_chat_media_router() -> APIRouter:
    from .routers.chat_media import router
    return router


def _load_call_history_router() -> APIRouter:
    from .routers.call_history import router
    return router


def _load_chat_export_router() -> APIRouter:
    from .routers.chat_export import router
    return router


def _load_chat_minutes_router() -> APIRouter:
    from .routers.chat_minutes import router
    return router


def _load_chat_send_router() -> APIRouter:
    from .routers.chat_send import router
    return router


def _load_scheduled_send_router() -> APIRouter:
    from .routers.scheduled_send import router
    return router


def _load_sns_export_router() -> APIRouter:
    from .routers.sns_export import router
    return router


def _load_sns_router() -> APIRouter:
    from .routers.sns import router
    return router


def _load_wrapped_router() -> APIRouter:
    from .routers.wrapped import router
    return router


def _load_biz_router() -> APIRouter:
    from .routers.biz import router
    return router


def _load_general_router() -> APIRouter:
    from .routers.general import router
    return router


def _load_favorites_router() -> APIRouter:
    from .routers.favorites import router
    return router


def _load_record_export_router() -> APIRouter:
    from .routers.record_export import router
    return router


def _load_system_router() -> APIRouter:
    from .routers.system import router
    return router


def _build_lazy_router_specs() -> tuple[_LazyRouterSpec, ...]:
    return (
        _LazyRouterSpec("ai_agent", ("/api/ai/agent",), _load_ai_agent_router),
        _LazyRouterSpec("auto_reply", ("/api/ai/auto-reply",), _load_auto_reply_router),
        _LazyRouterSpec("ai_insights", ("/api/ai/insights",), _load_ai_insights_router),
        _LazyRouterSpec("ai_knowledge", ("/api/ai/knowledge",), _load_ai_knowledge_router),
        _LazyRouterSpec("ai_referrals", ("/api/ai/referrals",), _load_ai_referrals_router),
        _LazyRouterSpec("local_search", ("/api/ai/local-search",), _load_local_search_router),
        _LazyRouterSpec("local_acceleration", ("/api/ai/local-acceleration",), _load_local_acceleration_router),
        _LazyRouterSpec("ai", ("/api/ai",), _load_ai_router),
        _LazyRouterSpec("library", ("/api/library",), _load_library_router),
        _LazyRouterSpec("unified_search", ("/api/search",), _load_unified_search_router),
        _LazyRouterSpec("data_backup", ("/api/data-backup",), _load_data_backup_router),
        _LazyRouterSpec("matters", ("/api/matters",), _load_matters_router),
        _LazyRouterSpec("time_machine", ("/api/time-machine",), _load_time_machine_router),
        _LazyRouterSpec("attachments", ("/api/attachments",), _load_attachments_router),
        _LazyRouterSpec("storage", ("/api/storage",), _load_storage_router),
        _LazyRouterSpec("admin", ("/api/admin",), _load_admin_router),
        _LazyRouterSpec("account_archive_export", ("/api/account/archive_export",), _load_account_archive_export_router),
        _LazyRouterSpec("wechat_detection", ("/api/current-account", "/api/wechat-detection", "/api/wechat"), _load_wechat_detection_router),
        _LazyRouterSpec("import_decrypted", ("/api/import_decrypted",), _load_import_decrypted_router),
        _LazyRouterSpec("snapshot_refresh", ("/api/decrypt/snapshot-refresh",), _load_snapshot_refresh_router),
        _LazyRouterSpec("decrypt", ("/api/decrypt", "/api/decrypt_stream"), _load_decrypt_router),
        _LazyRouterSpec("keys", ("/api/keys", "/api/get_keys", "/api/get_image_key", "/api/get_image_key_memory"), _load_keys_router),
        _LazyRouterSpec("media", ("/api/media",), _load_media_router),
        _LazyRouterSpec("mcp", ("/mcp",), _load_mcp_router),
        _LazyRouterSpec("chat_media", ("/api/chat/avatar", "/api/chat/media"), _load_chat_media_router),
        _LazyRouterSpec("call_history", ("/api/chat/calls",), _load_call_history_router),
        _LazyRouterSpec("chat_export", ("/api/chat/exports",), _load_chat_export_router),
        _LazyRouterSpec("chat_minutes", ("/api/chat/minutes",), _load_chat_minutes_router),
        _LazyRouterSpec(
            "chat_send",
            ("/api/chat/send", "/api/chat/status", "/api/chat/suggest_reply"),
            _load_chat_send_router,
            include_prefix="/api",
            include_tags=("chat_send",),
        ),
        _LazyRouterSpec("scheduled_send", ("/api/chat/scheduled-sends",), _load_scheduled_send_router),
        _LazyRouterSpec("sns_export", ("/api/sns/exports",), _load_sns_export_router),
        _LazyRouterSpec("sns", ("/api/sns",), _load_sns_router),
        _LazyRouterSpec("wrapped", ("/api/wrapped",), _load_wrapped_router),
        _LazyRouterSpec("biz", ("/api/biz",), _load_biz_router),
        _LazyRouterSpec("general", ("/api/general",), _load_general_router),
        _LazyRouterSpec("favorites", ("/api/favorites",), _load_favorites_router),
        _LazyRouterSpec("record_export", ("/api/records/export",), _load_record_export_router),
        _LazyRouterSpec("system", ("/api/system",), _load_system_router),
    )


class _LazyRouterRegistry:
    """Thread-safe on-demand router mounter that preserves SPA mount precedence."""

    def __init__(self, target_app: FastAPI, specs: tuple[_LazyRouterSpec, ...]) -> None:
        self._app = target_app
        self._specs = specs
        self._specs_by_name = {spec.name: spec for spec in specs}
        self._prefix_table: tuple[tuple[str, _LazyRouterSpec], ...] = tuple(
            sorted(
                ((prefix, spec) for spec in specs for prefix in spec.prefixes),
                key=lambda item: (-len(item[0]), item[0]),
            )
        )
        self._lock = threading.Lock()
        self._all_loaded = False

    @property
    def specs(self) -> tuple[_LazyRouterSpec, ...]:
        return self._specs

    @property
    def all_loaded(self) -> bool:
        return self._all_loaded

    def match_spec(self, normalized_path: str) -> _LazyRouterSpec | None:
        for prefix, spec in self._prefix_table:
            if _prefix_matches(normalized_path, prefix):
                return spec
        return None

    def load_spec(self, spec: _LazyRouterSpec) -> bool:
        if spec.loaded:
            return False
        with self._lock:
            if spec.loaded:
                return False
            router = spec.loader()
            app_router = self._app.router
            staging = APIRouter(
                redirect_slashes=app_router.redirect_slashes,
                dependency_overrides_provider=app_router.dependency_overrides_provider or self._app,
                route_class=app_router.route_class,
                default_response_class=app_router.default_response_class,
                dependencies=list(app_router.dependencies),
                callbacks=list(app_router.callbacks or []),
                deprecated=app_router.deprecated,
                include_in_schema=app_router.include_in_schema,
                responses=dict(app_router.responses),
                generate_unique_id_function=app_router.generate_unique_id_function,
                strict_content_type=getattr(app_router, "strict_content_type", True),
            )
            include_kwargs: dict[str, object] = {}
            if spec.include_prefix:
                include_kwargs["prefix"] = spec.include_prefix
            if spec.include_tags:
                include_kwargs["tags"] = list(spec.include_tags)
            staging.include_router(router, **include_kwargs)
            new_routes = list(staging.routes)
            current = list(self._app.router.routes)
            ui_index = next(
                (idx for idx, route in enumerate(current) if getattr(route, "name", None) == "ui"),
                len(current),
            )
            self._app.router.routes = current[:ui_index] + new_routes + current[ui_index:]
            self._app.openapi_schema = None
            spec.loaded = True
            if all(item.loaded for item in self._specs):
                self._all_loaded = True
            return True

    def ensure_all_loaded(self) -> None:
        if self._all_loaded:
            return
        for spec in self._specs:
            if not spec.loaded:
                self.load_spec(spec)
        with self._lock:
            if all(item.loaded for item in self._specs):
                self._all_loaded = True


async def _ui_assets_unavailable(_request: Request | None, exc: Exception):
    logger.error("UI assets unavailable: %s", exc)
    return JSONResponse(status_code=503, content={"detail": str(exc), "type": type(exc).__name__})


class _LazyExceptionHandlers(dict):
    """Expose UiAssetsUnavailableError handler lazily once chat_export_service is imported."""

    @staticmethod
    def _is_ui_assets_error_key(key: object) -> bool:
        export_mod = sys.modules.get("wechat_decrypt_tool.chat_export_service")
        exc_cls = getattr(export_mod, "UiAssetsUnavailableError", None) if export_mod is not None else None
        return exc_cls is not None and key is exc_cls

    def __contains__(self, key: object) -> bool:
        return super().__contains__(key) or self._is_ui_assets_error_key(key)

    def __getitem__(self, key):
        if super().__contains__(key):
            return super().__getitem__(key)
        if self._is_ui_assets_error_key(key):
            return _ui_assets_unavailable
        raise KeyError(key)

    def get(self, key, default=None):
        if super().__contains__(key):
            return super().__getitem__(key)
        if self._is_ui_assets_error_key(key):
            return _ui_assets_unavailable
        return default


class _LazyRouterMiddleware:
    """Mount matching secondary routers transparently before route dispatch."""

    def __init__(self, asgi_app, *, registry: _LazyRouterRegistry) -> None:
        self.app = asgi_app
        self._registry = registry

    async def __call__(self, scope, receive, send):
        scope_type = scope.get("type")
        if scope_type in {"http", "websocket"}:
            path = _normalize_route_path(scope.get("path", ""), scope.get("root_path", ""))
            if path in _OPENAPI_DOC_PATHS:
                if not self._registry.all_loaded:
                    await anyio.to_thread.run_sync(self._registry.ensure_all_loaded)
            else:
                spec = self._registry.match_spec(path)
                if spec is not None and not spec.loaded:
                    await anyio.to_thread.run_sync(self._registry.load_spec, spec)

        if scope_type != "http":
            await self.app(scope, receive, send)
            return

        response_started = False

        async def track_send(message):
            nonlocal response_started
            if message.get("type") == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, receive, track_send)
        except Exception as exc:
            export_mod = sys.modules.get("wechat_decrypt_tool.chat_export_service")
            exc_cls = getattr(export_mod, "UiAssetsUnavailableError", None) if export_mod is not None else None
            if exc_cls is not None and isinstance(exc, exc_cls) and not response_started:
                response = await _ui_assets_unavailable(None, exc)
                await response(scope, receive, send)
                return
            raise


app = FastAPI(
    title="xwechat",
    description="xwechat 本地微信数据浏览、导出与交互工具",
    version=APP_VERSION,
    lifespan=_lifespan,
)
app.exception_handlers = _LazyExceptionHandlers(app.exception_handlers)
app.state.desktop_app_lock_approved = False

_lazy_router_registry = _LazyRouterRegistry(app, _build_lazy_router_specs())
_orig_openapi = app.openapi


def _lazy_openapi():
    _lazy_router_registry.ensure_all_loaded()
    return _orig_openapi()


app.openapi = _lazy_openapi  # type: ignore[method-assign]

app.add_middleware(_LazyRouterMiddleware, registry=_lazy_router_registry)
app.add_middleware(SnapshotReadMiddleware)


@app.exception_handler(CredentialVaultLockedError)
async def _credential_vault_locked(_request: Request, exc: CredentialVaultLockedError):
    return JSONResponse({'code': exc.code, 'detail': str(exc)}, status_code=exc.status_code,
                        headers={'Cache-Control': 'no-store'})


@app.exception_handler(SnapshotRegistryError)
async def _snapshot_registry_error(request: Request, exc: SnapshotRegistryError):
    logger.error("Snapshot registry error: %s", exc, exc_info=True)
    return JSONResponse(status_code=409, content={"detail": str(exc), "type": type(exc).__name__})


@app.exception_handler(RuntimeSettingsError)
async def _runtime_settings_error(request: Request, exc: RuntimeSettingsError):
    logger.error("Runtime settings error: %s", exc, exc_info=True)
    return JSONResponse(status_code=500, content={"detail": str(exc), "type": type(exc).__name__})


# 设置自定义路由类
app.router.route_class = PathFixRoute

# Enable CORS for local frontend origins only
app.add_middleware(
    CORSMiddleware,
    expose_headers=['X-WCDA-AI-Trace', 'X-WCDA-AI-Diagnostic', 'Content-Disposition', 'X-Image-Variant'],
    allow_origins=[],
    allow_origin_regex=LOCAL_CORS_ORIGIN_REGEX,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.middleware("http")
async def _log_server_errors(request: Request, call_next):
    # Uvicorn applies its logging config after this module is imported. Reinstall
    # the idempotent filter before access logging runs for each request.
    install_sensitive_query_log_filter()
    return await log_server_errors_middleware(request_logger, request, call_next)


app.add_middleware(ChatRequestPerfMiddleware, logger=request_logger)
app.add_middleware(AppLockAccessMiddleware, require_desktop_approval=_desktop_child)
# Starlette executes middleware in LIFO order: register AccessControlMiddleware
# last so it runs first on incoming requests, ahead of CORSMiddleware.
app.add_middleware(AccessControlMiddleware)


# Tier 1 eager mount: health, app-lock, and core chat reading routes are ready immediately.
app.include_router(_health_router)
app.include_router(_app_lock_router)
app.include_router(_chat_router)
app.include_router(_chat_contacts_router)


@app.exception_handler(WeChatBridgeError)
async def wechat_bridge_error_handler(request: Request, exc: WeChatBridgeError):
    content: dict[str, object] = {"code": exc.code, "detail": exc.detail}
    if getattr(exc, "needs_review", False):
        content["needs_review"] = True
    return JSONResponse(
        status_code=exc.status_code,
        content=content,
    )


# Python's MIME database inherits Windows registry overrides.  Keep the
# generated frontend's static asset types deterministic across installations.
for _media_type, _suffix in (
    ("text/javascript", ".js"),
    ("text/javascript", ".mjs"),
    ("text/css", ".css"),
    ("application/json", ".json"),
    ("image/svg+xml", ".svg"),
):
    mimetypes.add_type(_media_type, _suffix)


class _SPAStaticFiles(StaticFiles):
    """StaticFiles with a SPA fallback (Nuxt generate output)."""

    _CONTENT_TYPE_OVERRIDES = {
        ".js": "text/javascript; charset=utf-8",
        ".mjs": "text/javascript; charset=utf-8",
        ".css": "text/css; charset=utf-8",
    }

    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._fallback_200 = Path(str(self.directory)) / "200.html"
        self._fallback_index = Path(str(self.directory)) / "index.html"

    @staticmethod
    def _normalize_path(path: str) -> str:
        # Starlette supplies filesystem paths using the host OS separator.
        return str(path or "").replace(os.sep, "/").strip().lstrip("/")

    @classmethod
    def _is_shell_path(cls, path: str) -> bool:
        normalized = cls._normalize_path(path)
        return normalized in {"", "index.html", "200.html", "_payload.json"} or normalized.startswith(
            "_payload.json/"
        )

    @classmethod
    def _apply_cache_headers(cls, path: str, response):
        normalized = cls._normalize_path(path)
        if cls._is_shell_path(normalized):
            response.headers["Cache-Control"] = "no-store, no-cache, must-revalidate"
            response.headers["Pragma"] = "no-cache"
            response.headers["Expires"] = "0"
        elif normalized.startswith("_nuxt/"):
            response.headers.setdefault("Cache-Control", "public, max-age=31536000, immutable")
        return response

    async def get_response(self, path: str, scope):  # type: ignore[override]
        normalized = self._normalize_path(path)
        # Do not serve a successful app shell for missing resources or API endpoints.
        is_view_path = normalized != "api" and not normalized.startswith("api/") and "." not in Path(path).name
        try:
            response = await super().get_response(path, scope)
        except StarletteHTTPException as exc:
            if exc.status_code != 404 or not is_view_path:
                raise
        else:
            if response.status_code != 404:
                content_type = self._CONTENT_TYPE_OVERRIDES.get(Path(normalized).suffix.lower())
                if content_type:
                    response.headers["content-type"] = content_type
                return self._apply_cache_headers(normalized, response)
            if not is_view_path:
                return response

        # Generated sites with 404.html return a response instead of raising.
        fallback = self._fallback_200 if self._fallback_200.exists() else self._fallback_index
        return self._apply_cache_headers(fallback.name, FileResponse(str(fallback)))


def _maybe_mount_frontend(
    target_app: FastAPI | None = None,
    *,
    default_ui_dir: Path | None = None,
) -> Path | None:
    """Serve the generated Nuxt static site at `/` if present.

    This keeps web + desktop UI identical when the desktop shell (Electron) loads
    http://127.0.0.1:<port>/ from the same backend that serves `/api/*`.
    """

    mount_app = app if target_app is None else target_app
    ui_dir_env = os.environ.get("WECHAT_TOOL_UI_DIR", "").strip()

    if ui_dir_env:
        ui_dir = Path(ui_dir_env)
        index_file = ui_dir / "index.html"
        if not index_file.is_file():
            from .chat_export_service import UiAssetsUnavailableError
            raise UiAssetsUnavailableError(
                f"WECHAT_TOOL_UI_DIR 指向的前端目录无效：缺少 {index_file}"
            )
    else:
        # Repo default: `frontend/.output/public` after `npm --prefix frontend run generate`.
        ui_dir = (
            default_ui_dir
            if default_ui_dir is not None
            else Path(__file__).resolve().parents[2] / "frontend" / ".output" / "public"
        )
        if not (ui_dir / "index.html").is_file():
            return None

    mount_app.mount("/", _SPAStaticFiles(directory=str(ui_dir), html=True), name="ui")
    logger.info("Serving frontend UI from: %s", ui_dir)
    return ui_dir


_maybe_mount_frontend()


if __name__ == "__main__":
    from .runtime_settings import (
        default_backend_host,
        read_effective_backend_host,
        read_effective_backend_port,
    )
    from .server_lifecycle import run_uvicorn_server

    host, _ = read_effective_backend_host(default=default_backend_host())
    port, _ = read_effective_backend_port(default=10392)
    run_uvicorn_server(app, host=host, port=port, log_config=None)
