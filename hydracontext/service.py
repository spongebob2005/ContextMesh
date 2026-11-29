"""ContextMesh — the agent context layer as a product endpoint.

Reads (plan) are fully concurrent; writes (record_session) are serialized
per process, matching HydraDB's single-writer-per-cell design.

Run:   uvicorn hydracontext.service:app --port 8000
Try:   curl -s localhost:8000/v1/plan -H 'Content-Type: application/json' \
         -d '{"task":"why is checkout failing in prod"}'
UI:    http://localhost:8000/
Docs:  http://localhost:8000/docs   (OpenAPI: /openapi.json)

Environment:
  CONTEXTSMESH_CORS_ORIGINS  comma-separated origins, or "*" (default "*")
  CONTEXTSMESH_API_KEY       optional API key; when set, /v1/plan, /v1/session,
                             and /v1/stats require X-API-Key: <key> or
                             Authorization: Bearer <key>
"""
from __future__ import annotations

import hmac
import json
import logging
import os
import threading
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Any

import httpx
from fastapi import Depends, FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
from fastapi.security import APIKeyHeader, HTTPAuthorizationCredentials, HTTPBearer
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field
from starlette.exceptions import HTTPException as StarletteHTTPException

from .config import CONFIG
from .dodo import (
    DodoError,
    EVENT_CHECKOUT_COMPLETED,
    EVENT_PAYMENT_FAILED,
    EVENT_PAYMENT_SUCCEEDED,
    EVENT_SUBSCRIPTION_CREATED,
    EVENT_SUBSCRIPTION_DELETED,
    EVENT_SUBSCRIPTION_UPDATED,
    FREE_TIER,
    PAID_TIERS,
    TIERS,
    dodo_client,
    entitlement_for,
    record_resolution,
    subscription_store,
)
from .store import HydraContextStore

logger = logging.getLogger("contextmesh")

# --------------------------------------------------------------------- app

app = FastAPI(
    title="ContextMesh API",
    version="0.2.0",
    description=(
        "Context packs for agent fleets. Send a task to `POST /v1/plan` and "
        "get back the skills, tool schemas, MCP servers, and resolved entities "
        "that task needs — planned by a HydraDB graph traversal in two "
        "round-trips. Write usage back with `POST /v1/session`.\n\n"
        "Reads are concurrent; session writes are serialized per process "
        "(HydraDB admits one writer per cell). Authentication is optional in "
        "this build: set `CONTEXTSMESH_API_KEY` to require `X-API-Key` or "
        "`Authorization: Bearer` on `/v1/*`, or terminate auth at your gateway."
    ),
    servers=[{"url": "http://localhost:8000", "description": "Self-hosted service"}],
    docs_url=None,
    redoc_url=None,
    openapi_tags=[
        {"name": "plan", "description": "Plan the context for a task."},
        {"name": "session", "description": "Record what an agent used."},
        {"name": "ops", "description": "Health, readiness, and graph stats."},
        {"name": "pilot", "description": "Pilot requests from the website."},
    ],
)

CORS_ORIGINS = [
    origin.strip()
    for origin in os.getenv("CONTEXTSMESH_CORS_ORIGINS", "*").split(",")
    if origin.strip()
]
app.add_middleware(
    CORSMiddleware,
    allow_origins=CORS_ORIGINS or ["*"],
    allow_credentials=False,  # no cookies; keeps "*" legal
    allow_methods=["*"],
    allow_headers=["*"],
    expose_headers=["X-Request-ID"],
)

store = HydraContextStore()
write_lock = threading.Lock()
pilot_lock = threading.Lock()

SITE_DIR = Path(__file__).resolve().parent.parent / "site"
BRAND_DIR = Path(__file__).resolve().parent.parent / "brand"
WEB_DIR = Path(__file__).resolve().parent.parent / "web"
RUNTIME_DIR = Path(__file__).resolve().parent.parent / ".runtime"

API_KEY = os.getenv("CONTEXTSMESH_API_KEY", "").strip()
# When true, /v1/plan enforces free-tier resolution limits and paid access
# based on the customer's Dodo subscription (identified by X-Customer-Email).
# Off by default so existing demos keep working; flip on for production.
ENFORCE_ENTITLEMENTS = os.getenv("CONTEXTSMESH_ENFORCE_ENTITLEMENTS", "").lower() in {
    "1",
    "true",
    "yes",
    "on",
}

# Serve the product website (site/) with fallbacks for the legacy demo (web/).
if SITE_DIR.is_dir():
    app.mount("/assets", StaticFiles(directory=SITE_DIR / "assets"), name="assets")
    if BRAND_DIR.is_dir():
        app.mount("/brand", StaticFiles(directory=BRAND_DIR), name="brand")


# ------------------------------------------------------------------ schemas


class PlanRequest(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "task": "why is checkout failing in prod",
                "top_k": 3,
            }
        }
    )

    task: str = Field(
        ...,
        min_length=1,
        max_length=2000,
        description="The task in human language.",
        examples=["why is checkout failing in prod"],
    )
    top_k: int = Field(
        3,
        ge=1,
        le=10,
        description="Maximum number of matching skills to traverse.",
    )


class EntityOut(BaseModel):
    entity_id: int | None = Field(None, description="Graph vertex id of the entity.")
    name: str = Field(..., description="Canonical name, e.g. checkout-api.")
    kind: str | None = Field(None, description="service, database, environment, ...")


class ToolOut(BaseModel):
    id: int | None = None
    tool: str = Field(..., description="Tool name to bind in the agent runtime.")
    kind: str | None = None
    tool_schema: str | None = Field(
        None,
        alias="schema_json",
        description="JSON schema for the tool.",
    )
    server: str | None = Field(None, description="MCP server that serves the tool.")
    server_id: int | None = None


class MCPServerOut(BaseModel):
    id: int | None = None
    name: str = Field(..., description="MCP server name, e.g. k8s.")
    command: str | None = Field(None, description="Command that starts the server.")


class PlanResponse(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "skills": ["incident-triage"],
                "tools": [
                    {
                        "id": 205,
                        "tool": "get_events",
                        "kind": "mcp_tool",
                        "schema_json": "{\"name\":\"get_events\",...}",
                        "server": "k8s",
                        "server_id": 303,
                    }
                ],
                "mcp_servers": [
                    {"id": 303, "name": "k8s", "command": "npx -y mcp-server-kubernetes"}
                ],
                "resolved_entities": {
                    "checkout": {"entity_id": 402, "name": "checkout-api", "kind": "service"},
                    "prod": {"entity_id": 406, "name": "prod-us", "kind": "environment"},
                },
                "graph_round_trips": 2,
                "context_ms": 7.0,
            }
        }
    )

    skills: list[str] = Field(..., description="Matched skill names.")
    tools: list[ToolOut] = Field(..., description="Only the tools this task needs.")
    mcp_servers: list[MCPServerOut] = Field(..., description="Servers behind those tools.")
    resolved_entities: dict[str, EntityOut] = Field(
        ..., description="Mention -> canonical entity."
    )
    graph_round_trips: int = Field(..., description="Graph queries used to build the pack.")
    context_ms: float = Field(..., description="Time spent in the graph, in milliseconds.")


class SessionRequest(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "task": "why is checkout failing in prod",
                "used_tools": ["get_pod_status", "get_events"],
                "resolutions": {"checkout": "checkout-api", "prod": "prod-us"},
            }
        }
    )

    task: str = Field(..., min_length=1, max_length=2000)
    used_tools: list[str] = Field(
        default_factory=list,
        max_length=64,
        description="Tool names the agent actually called.",
    )
    resolutions: dict[str, str] = Field(
        default_factory=dict,
        description="Mention -> canonical entity name the agent used.",
    )


class SessionResponse(BaseModel):
    session_id: str = Field(..., description="Id of the recorded Session vertex.")


class HealthResponse(BaseModel):
    ok: bool
    graph: str
    graph_reachable: bool


class StatsResponse(BaseModel):
    Skill: int
    Tool: int
    MCPServer: int
    Entity: int
    Alias: int
    Session: int


class PilotRequest(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "name": "Ada Lovelace",
                "email": "ada@example.com",
                "company": "Analytical Engines",
                "note": "Two LangGraph agents, ~40 tasks/day.",
            }
        }
    )

    name: str = Field(..., min_length=1, max_length=120)
    email: str = Field(
        ...,
        min_length=3,
        max_length=254,
        pattern=r"^[^@\s]+@[^@\s]+\.[^@\s]+$",
        description="Work email.",
    )
    company: str = Field("", max_length=160)
    note: str = Field("", max_length=2000, description="What are you building?")


class PilotResponse(BaseModel):
    ok: bool
    message: str


# ------------------------------------------------------- payments (Dodo)


class CheckoutRequest(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "price_id": "price_team_monthly",
                "customer_email": "ada@example.com",
                "customer_name": "Ada Lovelace",
            }
        }
    )

    price_id: str = Field(
        ...,
        description="Dodo price ID for the tier (from your Dodo dashboard).",
    )
    customer_email: str = Field(
        ..., min_length=3, max_length=254, description="Customer work email."
    )
    customer_name: str = Field(
        "", max_length=160, description="Customer display name."
    )


class CheckoutResponse(BaseModel):
    checkout_url: str = Field(
        ..., description="Hosted Dodo checkout URL to redirect to."
    )
    session_id: str | None = Field(None, description="Dodo checkout session id.")
    customer_id: str | None = Field(None, description="Dodo customer id.")


class SubscriptionResponse(BaseModel):
    customer_email: str
    tier: str = Field(..., description="free | team | enterprise")
    status: str = Field(
        ...,
        description="none | active | trialing | past_due | canceled | incomplete",
    )
    allowed: bool = Field(
        ..., description="Whether the customer may call /v1/plan right now."
    )
    reason: str | None = Field(
        None, description="Why access was denied, when applicable."
    )
    resolutions_this_month: int = Field(
        0, description="Plan resolutions used this month (free tier)."
    )
    monthly_limit: int | None = Field(
        None, description="Free-tier monthly resolution cap, if any."
    )


class PortalRequest(BaseModel):
    customer_email: str = Field(
        ..., min_length=3, max_length=254, description="Customer work email."
    )
    return_url: str | None = Field(
        None, description="URL to return to after the customer exits the portal."
    )


class PortalResponse(BaseModel):
    portal_url: str = Field(
        ..., description="Dodo customer portal URL to redirect to."
    )


class ErrorDetail(BaseModel):
    code: str = Field(..., description="Stable machine-readable error code.")
    message: str = Field(..., description="Human-readable summary.")
    request_id: str | None = Field(None, description="Request ID for support and logs.")
    details: list[dict[str, Any]] | None = Field(
        None, description="Validation details, when applicable."
    )


class ErrorResponse(BaseModel):
    model_config = ConfigDict(
        json_schema_extra={
            "example": {
                "error": {
                    "code": "graph_unavailable",
                    "message": "Graph backend unavailable.",
                    "request_id": "9f2c1a7b4e01",
                }
            }
        }
    )

    error: ErrorDetail


ERROR_RESPONSES = {
    401: {"model": ErrorResponse, "description": "Missing or invalid API key."},
    422: {"model": ErrorResponse, "description": "Request validation failed."},
    500: {"model": ErrorResponse, "description": "Unexpected server error."},
}
GRAPH_ERROR_RESPONSES = {
    **ERROR_RESPONSES,
    503: {"model": ErrorResponse, "description": "HydraDB is unavailable."},
}


# ------------------------------------------------------------------- middleware


@app.middleware("http")
async def request_id_middleware(request: Request, call_next):
    request_id = request.headers.get("X-Request-ID") or uuid.uuid4().hex[:12]
    request.state.request_id = request_id
    response = await call_next(request)
    response.headers["X-Request-ID"] = request_id
    return response


# --------------------------------------------------------------------- errors


def _request_id(request: Request) -> str | None:
    return getattr(request.state, "request_id", None)


@app.exception_handler(StarletteHTTPException)
async def http_exception_handler(request: Request, exc: StarletteHTTPException):
    detail = exc.detail if isinstance(exc.detail, str) else "request failed"
    code = {
        400: "bad_request",
        401: "unauthorized",
        403: "forbidden",
        404: "not_found",
        405: "method_not_allowed",
        429: "rate_limited",
        503: "graph_unavailable",
    }.get(exc.status_code, "http_error")
    return JSONResponse(
        status_code=exc.status_code,
        content={
            "error": {
                "code": code,
                "message": detail,
                "request_id": _request_id(request),
            }
        },
        headers=exc.headers,
    )


@app.exception_handler(RequestValidationError)
async def validation_exception_handler(request: Request, exc: RequestValidationError):
    return JSONResponse(
        status_code=422,
        content={
            "error": {
                "code": "invalid_request",
                "message": "Request validation failed.",
                "request_id": _request_id(request),
                "details": json.loads(json.dumps(exc.errors(), default=str)),
            }
        },
    )


@app.exception_handler(Exception)
async def unhandled_exception_handler(request: Request, exc: Exception):
    logger.exception("unhandled error on %s", request.url.path)
    return JSONResponse(
        status_code=500,
        content={
            "error": {
                "code": "internal_error",
                "message": "Unexpected server error.",
                "request_id": _request_id(request),
            }
        },
    )


# ----------------------------------------------------------------------- auth


api_key_header = APIKeyHeader(name="X-API-Key", auto_error=False)
bearer_scheme = HTTPBearer(auto_error=False)


def require_api_key(
    key: str | None = Depends(api_key_header),
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> None:
    """Optional API-key auth. Off unless CONTEXTSMESH_API_KEY is set."""
    if not API_KEY:
        return
    token = (key or "").strip()
    if not token and credentials and credentials.scheme.lower() == "bearer":
        token = credentials.credentials.strip()
    if not token or not hmac.compare_digest(token, API_KEY):
        raise HTTPException(
            status_code=401,
            detail="Missing or invalid API key.",
            headers={"WWW-Authenticate": "Bearer"},
        )


def _graph_call(operation: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
    try:
        return operation(*args, **kwargs)
    except (httpx.HTTPError, RuntimeError) as exc:
        logger.warning("HydraDB request failed (%s)", type(exc).__name__)
        raise HTTPException(
            status_code=503,
            detail="Graph backend unavailable.",
        ) from exc


# ------------------------------------------------------------------- website


@app.get("/", include_in_schema=False)
def ui():
    index = SITE_DIR / "index.html"
    if index.is_file():
        return FileResponse(index)
    return FileResponse(WEB_DIR / "index.html")


@app.get("/styles.css", include_in_schema=False)
def styles():
    path = SITE_DIR / "styles.css"
    return FileResponse(path) if path.is_file() else FileResponse(WEB_DIR / "styles.css")


@app.get("/app.js", include_in_schema=False)
def app_js():
    path = SITE_DIR / "app.js"
    return FileResponse(path) if path.is_file() else FileResponse(WEB_DIR / "app.js")


@app.get("/fixtures.js", include_in_schema=False)
def fixtures():
    path = SITE_DIR / "fixtures.js"
    return FileResponse(path) if path.is_file() else FileResponse(WEB_DIR / "fixtures.js")


@app.get("/docs", include_in_schema=False)
@app.get("/docs/", include_in_schema=False)
def docs_ui():
    path = SITE_DIR / "docs" / "index.html"
    if path.is_file():
        return FileResponse(path)
    raise HTTPException(status_code=404, detail="Docs not found.")


@app.get("/docs/docs.css", include_in_schema=False)
def docs_css():
    path = SITE_DIR / "docs" / "docs.css"
    if path.is_file():
        return FileResponse(path, media_type="text/css")
    raise HTTPException(status_code=404, detail="Not found.")


@app.get("/docs/docs.js", include_in_schema=False)
def docs_js():
    path = SITE_DIR / "docs" / "docs.js"
    if path.is_file():
        return FileResponse(path, media_type="application/javascript")
    raise HTTPException(status_code=404, detail="Not found.")


# ----------------------------------------------------------------------- ops


def _graph_reachable() -> bool:
    reachable = store.ping()
    if not reachable:
        logger.warning("graph health check failed")
    return reachable


@app.get(
    "/health",
    response_model=HealthResponse,
    tags=["ops"],
    summary="Liveness and graph reachability",
)
def health():
    reachable = _graph_reachable()
    return {"ok": True, "graph": CONFIG.namespace, "graph_reachable": reachable}


@app.get(
    "/ready",
    response_model=HealthResponse,
    tags=["ops"],
    summary="Readiness (503 when the graph is unreachable)",
    responses={503: {"model": HealthResponse}},
)
def ready():
    reachable = _graph_reachable()
    body = {"ok": reachable, "graph": CONFIG.namespace, "graph_reachable": reachable}
    return JSONResponse(status_code=200 if reachable else 503, content=body)


@app.get(
    "/v1/stats",
    response_model=StatsResponse,
    tags=["ops"],
    summary="Graph counts by label",
    dependencies=[Depends(require_api_key)],
    responses=GRAPH_ERROR_RESPONSES,
)
def stats():
    return _graph_call(store.stats)


# ---------------------------------------------------------------------- plan


@app.post(
    "/v1/plan",
    response_model=PlanResponse,
    tags=["plan"],
    summary="Plan context for a task",
    description=(
        "Returns the skills matched for the task, only the tools those skills "
        "need, the MCP servers behind them, and mention-to-entity resolutions. "
        "Two graph round-trips for the demo graph."
    ),
    dependencies=[Depends(require_api_key)],
    responses=GRAPH_ERROR_RESPONSES,
)
def plan(req: PlanRequest, request: Request):
    customer_email = _customer_email_from_request(request)
    ent = _entitlement_or_402(customer_email)
    if ent is not None and not ent["allowed"]:
        raise HTTPException(
            status_code=402,
            detail=ent["reason"] or "entitlement_required",
            headers={"X-Entitlement-Reason": ent["reason"] or "entitlement_required"},
        )
    pack = _graph_call(store.plan, req.task, top_k=req.top_k)
    # Count this plan resolution against the customer's free-tier quota.
    if customer_email and ENFORCE_ENTITLEMENTS:
        record_resolution(customer_email)
    return {
        "skills": [s["name"] for s in pack.skills],
        "tools": pack.tools,
        "mcp_servers": pack.mcp_servers,
        "resolved_entities": pack.entities,
        "graph_round_trips": pack.round_trips(),
        "context_ms": round(sum(ms for _, ms in pack.queries), 1),
    }


# ------------------------------------------------------------------- session


@app.post(
    "/v1/session",
    response_model=SessionResponse,
    tags=["session"],
    summary="Record what the agent used",
    description=(
        "Writes one Session vertex, increments usage counters for the tools "
        "actually called, and learns mention->entity aliases. Writes are "
        "serialized per process to match HydraDB's one-writer-per-cell model."
    ),
    dependencies=[Depends(require_api_key)],
    responses=GRAPH_ERROR_RESPONSES,
)
def session(req: SessionRequest):
    with write_lock:  # HydraDB: at most one writer per cell
        sid = _graph_call(
            store.record_session, req.task, req.used_tools, req.resolutions
        )
    return {"session_id": sid}


# --------------------------------------------------------------------- pilot


@app.post(
    "/v1/pilot",
    response_model=PilotResponse,
    tags=["pilot"],
    summary="Request a pilot",
    description="Stores a pilot request from the website as a JSON line.",
    responses={
        422: ERROR_RESPONSES[422],
        500: ERROR_RESPONSES[500],
    },
)
def pilot(req: PilotRequest):
    record = {
        "at": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
        "name": req.name,
        "email": req.email,
        "company": req.company,
        "note": req.note,
    }
    RUNTIME_DIR.mkdir(parents=True, exist_ok=True)
    path = RUNTIME_DIR / "pilots.jsonl"
    with pilot_lock:
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    return {"ok": True, "message": "Thanks — we'll be in touch."}


# ------------------------------------------------------------------ payments


def _customer_email_from_request(request: Request) -> str | None:
    """Identify the caller by the optional X-Customer-Email header."""
    return (request.headers.get("X-Customer-Email") or "").strip() or None


def _entitlement_or_402(customer_email: str | None) -> dict[str, Any] | None:
    """Return an entitlement dict when enforcement is on and allowed, else a
    402 error response (or None when enforcement is off / no customer given)."""
    if not ENFORCE_ENTITLEMENTS:
        return None
    if not customer_email:
        return {
            "allowed": False,
            "tier": FREE_TIER,
            "status": "none",
            "reason": "customer_email_required",
            "resolutions_this_month": 0,
            "monthly_limit": TIERS[FREE_TIER].get("monthly_resolution_limit"),
        }
    ent = entitlement_for(customer_email)
    if not ent["allowed"]:
        return ent
    return ent


@app.post(
    "/v1/payments/checkout",
    response_model=CheckoutResponse,
    tags=["payments"],
    summary="Create a Dodo checkout session",
    description=(
        "Creates a Dodo Payments checkout session for a pricing tier and "
        "returns the hosted checkout URL to redirect the customer to. The "
        "customer is created in Dodo if they don't exist yet. Requires "
        "DODO_API_KEY and a Dodo price ID for the tier."
    ),
    responses={
        400: {"model": ErrorResponse, "description": "Missing or invalid input."},
        401: {"model": ErrorResponse, "description": "Dodo not configured."},
        500: {"model": ErrorResponse, "description": "Dodo API error."},
        502: {"model": ErrorResponse, "description": "Dodo API unreachable."},
    },
)
def payments_checkout(
    req: CheckoutRequest, request: Request
):
    client = dodo_client()
    if not client.config.api_key:
        raise HTTPException(
            status_code=401,
            detail="Dodo Payments is not configured (set DODO_API_KEY).",
        )
    try:
        result = client.create_checkout_session(
            customer_email=req.customer_email,
            price_id=req.price_id,
            success_url=f"{client.config.public_url}/payments/success",
            cancel_url=f"{client.config.public_url}/payments/cancel",
            metadata={
                "customer_name": req.customer_name,
                "source": "contextmesh-site",
            },
        )
    except DodoError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    checkout_url = result.get("checkout_url") or result.get("url")
    if not checkout_url:
        raise HTTPException(
            status_code=502,
            detail="Dodo did not return a checkout URL.",
        )
    return {
        "checkout_url": checkout_url,
        "session_id": result.get("id"),
        "customer_id": result.get("customer_id") or result.get("customer", {}).get("id"),
    }


@app.get(
    "/v1/payments/subscription",
    response_model=SubscriptionResponse,
    tags=["payments"],
    summary="Get a customer's subscription / entitlement",
    description=(
        "Returns the customer's Dodo-backed subscription tier and whether "
        "they may call /v1/plan. Identifies the customer by X-Customer-Email."
    ),
    responses={
        400: {"model": ErrorResponse, "description": "X-Customer-Email required."},
    },
)
def payments_subscription(request: Request):
    customer_email = _customer_email_from_request(request)
    if not customer_email:
        raise HTTPException(
            status_code=400,
            detail="X-Customer-Email header is required.",
        )
    ent = entitlement_for(customer_email)
    return {
        "customer_email": customer_email,
        "tier": ent["tier"],
        "status": ent["status"],
        "allowed": ent["allowed"],
        "reason": ent["reason"],
        "resolutions_this_month": ent["resolutions_this_month"],
        "monthly_limit": ent["monthly_limit"],
    }


@app.post(
    "/v1/payments/portal",
    response_model=PortalResponse,
    tags=["payments"],
    summary="Open the Dodo customer portal",
    description=(
        "Creates a Dodo customer portal session so the customer can manage "
        "their subscription and billing details. Returns the portal URL to "
        "redirect to."
    ),
    responses={
        400: {"model": ErrorResponse, "description": "X-Customer-Email required."},
        401: {"model": ErrorResponse, "description": "Dodo not configured."},
        502: {"model": ErrorResponse, "description": "Dodo API error."},
    },
)
def payments_portal(req: PortalRequest, request: Request):
    client = dodo_client()
    if not client.config.api_key:
        raise HTTPException(
            status_code=401,
            detail="Dodo Payments is not configured (set DODO_API_KEY).",
        )
    store = subscription_store()
    rec = store.get_by_email(req.customer_email)
    customer_id = rec.customer_id if rec else ""
    if not customer_id:
        # Create the Dodo customer on demand so the portal works for new emails.
        try:
            customer = client.ensure_customer(req.customer_email)
            customer_id = customer["id"]
            store.upsert(
                SubscriptionRecord(
                    customer_email=req.customer_email,
                    customer_id=customer_id,
                    tier=FREE_TIER,
                    status="none",
                )
            )
        except DodoError as exc:
            raise HTTPException(status_code=502, detail=str(exc)) from exc
    try:
        result = client.create_portal_session(
            customer_id,
            return_url=req.return_url or f"{client.config.public_url}/pricing",
        )
    except DodoError as exc:
        raise HTTPException(status_code=502, detail=str(exc)) from exc
    portal_url = result.get("link") or result.get("url") or result.get("portal_url")
    if not portal_url:
        raise HTTPException(
            status_code=502, detail="Dodo did not return a portal URL."
        )
    return {"portal_url": portal_url}


@app.post(
    "/v1/payments/webhook",
    tags=["payments"],
    summary="Dodo Payments webhook endpoint",
    description=(
        "Receives Dodo Payments webhook events (payment succeeded, "
        "subscription created/updated/deleted, ...), verifies the signature, "
        "and updates the local subscription ledger. Configure this URL "
        "(/v1/payments/webhook) in your Dodo dashboard webhook settings."
    ),
    responses={
        400: {"model": ErrorResponse, "description": "Invalid signature or payload."},
        401: {"model": ErrorResponse, "description": "Webhook secret not configured."},
    },
)
def payments_webhook(request: Request):
    client = dodo_client()
    if not client.config.webhook_secret:
        raise HTTPException(
            status_code=401,
            detail="Dodo webhook secret is not configured (set DODO_WEBHOOK_SECRET).",
        )
    # Read the raw body for signature verification.
    body = sync_read_body(request)
    signature = request.headers.get(client.config.signature_header)
    if not DodoClient.verify_signature(body, signature, client.config.webhook_secret, client.config.signature_header):
        raise HTTPException(status_code=400, detail="Invalid webhook signature.")

    try:
        event = json.loads(body.decode("utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise HTTPException(status_code=400, detail="Invalid JSON payload.") from exc

    event_type = event.get("type") or event.get("event") or event.get("kind")
    data = event.get("data") or event.get("object") or {}
    store = subscription_store()

    customer_email = (
        data.get("customer_email")
        or data.get("customer", {}).get("email")
        or (event.get("metadata") or {}).get("customer_email")
    )
    customer_id = data.get("customer_id") or data.get("customer", {}).get("id")
    subscription_id = data.get("subscription") or data.get("subscription_id")
    status = data.get("status") or "active"

    _apply_webhook_event(store, event_type, customer_email, customer_id, subscription_id, status, event)
    return {"ok": True, "received": event_type}


@app.get("/payments/success", include_in_schema=False)
def payments_success():
    path = SITE_DIR / "payments-success.html"
    return FileResponse(path) if path.is_file() else JSONResponse(
        {"ok": True, "message": "Payment succeeded. You can close this page."}
    )


@app.get("/payments/cancel", include_in_schema=False)
def payments_cancel():
    path = SITE_DIR / "payments-cancel.html"
    return FileResponse(path) if path.is_file() else JSONResponse(
        {"ok": True, "message": "Checkout was canceled. You can try again."}
    )


def sync_read_body(request: Request) -> bytes:
    """Read the full request body (Starlette bodies are async; this helper is
    used in a sync def route so we buffer via the ASGI receive channel)."""
    # FastAPI / Starlette: request.body() is async. Since this route is sync,
    # pull from the scoped receive channel directly.
    import asyncio

    async def _read() -> bytes:
        chunks = []
        more = True
        while more:
            message = await request.receive()
            chunks.append(message.get("body", b""))
            more = message.get("more_body", False)
        return b"".join(chunks)

    try:
        loop = asyncio.get_event_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
    return loop.run_until_complete(_read())


def _apply_webhook_event(
    store: SubscriptionStore,
    event_type: str | None,
    customer_email: str | None,
    customer_id: str | None,
    subscription_id: str | None,
    status: str | None,
    event: dict[str, Any],
) -> None:
    """Mutate the local subscription ledger in response to a Dodo event."""
    if not customer_email:
        logger.warning("webhook event %s has no customer email; skipping", event_type)
        return

    rec = store.get_by_email(customer_email)
    if rec is None:
        rec = SubscriptionRecord(
            customer_email=customer_email,
            customer_id=customer_id or "",
            tier=FREE_TIER,
            status="none",
        )

    if customer_id:
        rec.customer_id = customer_id
    if subscription_id:
        rec.dodo_subscription_id = subscription_id

    metadata = dict(rec.metadata or {})
    metadata["last_event"] = event_type
    metadata["last_event_at"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    rec.metadata = metadata

    et = (event_type or "").lower()
    if et in {EVENT_SUBSCRIPTION_CREATED, EVENT_CHECKOUT_COMPLETED, EVENT_PAYMENT_SUCCEEDED}:
        rec.status = status or "active"
        if et == EVENT_SUBSCRIPTION_CREATED:
            rec.tier = (
                data_tier(event) or rec.tier or FREE_TIER
            )
    elif et == EVENT_SUBSCRIPTION_UPDATED:
        rec.status = status or rec.status
        rec.tier = data_tier(event) or rec.tier
    elif et in {EVENT_SUBSCRIPTION_DELETED, EVENT_PAYMENT_FAILED}:
        rec.status = "canceled" if et == EVENT_SUBSCRIPTION_DELETED else "past_due"

    rec.updated_at = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
    store.upsert(rec)
    logger.info(
        "applied dodo webhook %s for %s -> tier=%s status=%s",
        event_type,
        customer_email,
        rec.tier,
        rec.status,
    )


def data_tier(event: dict[str, Any]) -> str | None:
    """Best-effort extraction of the subscribed tier from a Dodo event."""
    data = event.get("data") or event.get("object") or {}
    for key in ("price_id", "price", "plan", "tier", "product"):
        val = data.get(key)
        if isinstance(val, str) and val:
            return val
        if isinstance(val, dict):
            for sub in ("id", "name", "nickname", "tier"):
                if val.get(sub):
                    return str(val[sub])
    return None
