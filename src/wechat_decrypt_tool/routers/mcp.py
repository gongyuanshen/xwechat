from __future__ import annotations

import os
import sys
from pathlib import Path
from typing import Any

from fastapi import APIRouter, Request
from fastapi.responses import JSONResponse, PlainTextResponse

from ..mcp.protocol import handle_jsonrpc_payload, parse_error_response
from ..mcp.registry import McpToolContext, bind_mcp_context
from ..mcp.tools import MCP_REGISTRY
from ..mcp_clients import McpClientScope, authenticate_mcp_token

router = APIRouter()

SKILL_NAME = "wechat-mcp-copilot"
ENV_SKILL_ROOT = "WECHAT_TOOL_SKILL_ROOT"


def _candidate_skill_roots() -> list[Path]:
    """Return possible locations for the MCP skill in source and packaged builds.

    Development runs can read from the repository root. PyInstaller onefile builds
    extract ``--add-data`` payloads under ``sys._MEIPASS``, so relying on
    ``Path(__file__).parents[3]`` alone points at the wrong temporary parent.
    """

    candidates: list[Path] = []
    seen: set[str] = set()

    def add(candidate: Path | str | None) -> None:
        if candidate is None:
            return
        try:
            path = Path(candidate).expanduser()
        except Exception:
            return
        key = str(path).lower()
        if not key or key in seen:
            return
        seen.add(key)
        candidates.append(path)

    env_root = str(os.environ.get(ENV_SKILL_ROOT, "") or "").strip()
    if env_root:
        env_path = Path(env_root)
        add(env_path)
        if env_path.name != SKILL_NAME:
            add(env_path / SKILL_NAME)

    pyinstaller_root = getattr(sys, "_MEIPASS", None)
    if pyinstaller_root:
        add(Path(pyinstaller_root) / "skills" / SKILL_NAME)

    if getattr(sys, "frozen", False):
        try:
            add(Path(sys.executable).resolve().parent / "skills" / SKILL_NAME)
        except Exception:
            pass

    module_path = Path(__file__).resolve()
    for parent in module_path.parents:
        add(parent / "skills" / SKILL_NAME)

    return candidates


def _find_skill_root() -> Path | None:
    for candidate in _candidate_skill_roots():
        if (candidate / "SKILL.md").is_file():
            return candidate
    return None


def _extract_mcp_token(request: Request) -> str:
    auth = str(request.headers.get("authorization") or "").strip()
    if auth.lower().startswith("bearer "):
        return auth[7:].strip()

    header_token = str(request.headers.get("x-mcp-token") or "").strip()
    if header_token:
        return header_token

    return str(request.query_params.get("token") or "").strip()


def _mcp_unauthorized() -> JSONResponse:
    return JSONResponse(
        {"status": "error", "message": "Invalid or missing MCP token."},
        status_code=401,
        headers={"WWW-Authenticate": "Bearer"},
    )


def _authenticate_mcp_request(request: Request) -> McpClientScope | None:
    provided = _extract_mcp_token(request)
    return authenticate_mcp_token(provided)


def _verify_mcp_token(request: Request) -> bool:
    return _authenticate_mcp_request(request) is not None


def _read_skill_bundle() -> dict[str, Any]:
    skill_root = _find_skill_root()
    if skill_root is None:
        candidates = [str(path) for path in _candidate_skill_roots()]
        entry_path = Path(candidates[0]) / "SKILL.md" if candidates else Path("skills") / SKILL_NAME / "SKILL.md"
        return {
            "status": "error",
            "message": "Skill not found.",
            "path": str(entry_path),
            "candidates": candidates,
        }

    entry_path = skill_root / "SKILL.md"
    if not entry_path.is_file():
        return {
            "status": "error",
            "message": "Skill not found.",
            "path": str(entry_path),
        }

    references = []
    bundle_parts = [entry_path.read_text(encoding="utf-8")]
    references_dir = skill_root / "references"
    if references_dir.is_dir():
        for ref_path in sorted(references_dir.glob("*.md")):
            content = ref_path.read_text(encoding="utf-8")
            rel_path = ref_path.relative_to(skill_root).as_posix()
            references.append({"path": rel_path, "content": content})
            bundle_parts.append(f"\n\n---\n# {rel_path}\n\n{content}")

    return {
        "status": "success",
        "name": "wechat-mcp-copilot",
        "version": "1.0.0",
        "entry": "SKILL.md",
        "root": str(skill_root),
        "entryContent": bundle_parts[0],
        "references": references,
        "bundleText": "".join(bundle_parts),
    }


@router.get("/mcp", summary="MCP endpoint")
def mcp_get(request: Request):
    if not _verify_mcp_token(request):
        return _mcp_unauthorized()
    return PlainTextResponse("Use POST with JSON-RPC 2.0.", status_code=405, headers={"Allow": "POST"})


@router.get("/mcp/skill/bundle", summary="MCP skill bundle")
def mcp_skill_bundle(request: Request):
    if not _verify_mcp_token(request):
        return _mcp_unauthorized()
    payload = _read_skill_bundle()
    status_code = 200 if payload.get("status") == "success" else 404
    return JSONResponse(payload, status_code=status_code)


@router.get("/mcp/skill", summary="MCP skill text")
def mcp_skill_text(request: Request):
    if not _verify_mcp_token(request):
        return _mcp_unauthorized()
    payload = _read_skill_bundle()
    if payload.get("status") != "success":
        return PlainTextResponse(str(payload.get("message") or "Skill not found."), status_code=404)
    return PlainTextResponse(str(payload.get("bundleText") or ""), media_type="text/markdown; charset=utf-8")


@router.post("/mcp", summary="MCP JSON-RPC endpoint")
async def mcp_post(request: Request):
    client_scope = _authenticate_mcp_request(request)
    if client_scope is None:
        return _mcp_unauthorized()

    try:
        payload: Any = await request.json()
    except Exception:
        return JSONResponse(parse_error_response(), status_code=400)

    context = McpToolContext(request=request, client_scope=client_scope)
    scoped_registry = MCP_REGISTRY.scoped(context)
    with bind_mcp_context(context):
        result = await handle_jsonrpc_payload(payload, scoped_registry, context)
    if result is None:
        return PlainTextResponse("", status_code=202)
    return JSONResponse(result)
