"""Dodo Payments billing integration for ContextMesh.

Integrates Dodo Payments checkout sessions, the customer portal, and webhook
events so ContextMesh can sell usage-based access to the hosted API.

All Dodo-specific calls live in :class:`DodoClient`. Subscription state is
tracked locally in ``.runtime/subscriptions.jsonl`` (same pattern as the pilot
JSONL store) so we can enforce free-tier limits and grant paid access once Dodo
confirms payment via webhook.

Notes
-----
- Dodo Payments exposes a REST API plus official server SDKs (Python included).
  This integration talks to the REST API directly via ``httpx`` (already a
  project dependency) so there is one fewer dependency to pin.
- The endpoint paths and response shapes below match Dodo's documented checkout
  session and webhook patterns. **Verify them against**
  https://docs.dodopayments.com/api-reference/ **and your Dodo dashboard before
  switching to live mode.** Price IDs, the webhook secret, and the environment
  (test/live) come from your Dodo dashboard and are injected via env vars.
"""

from __future__ import annotations

import hashlib
import hmac
import json
import os
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from .config import CONFIG

RUNTIME_DIR = Path(__file__).resolve().parent.parent / ".runtime"
SUBSCRIPTIONS_PATH = RUNTIME_DIR / "subscriptions.jsonl"

DEFAULT_DODO_BASE_URL = "https://api.dodopayments.com"

# Pricing tiers (shapes from PITCH.md). Price IDs are created in your Dodo
# dashboard and injected via env so the code never hardcodes billing config.
TIERS: dict[str, dict[str, Any]] = {
    "free": {
        "name": "Free",
        "price_id": os.getenv("DODO_PRICE_FREE", ""),
        "monthly_resolution_limit": 1000,
        "usd_per_1k_resolutions": 0.0,
    },
    "team": {
        "name": "Team",
        "price_id": os.getenv("DODO_PRICE_TEAM", ""),
        "monthly_resolution_limit": None,
        "usd_per_1k_resolutions": 0.40,
    },
    "enterprise": {
        "name": "Enterprise",
        "price_id": os.getenv("DODO_PRICE_ENTERPRISE", ""),
        "monthly_resolution_limit": None,
        "usd_per_1k_resolutions": None,  # custom / negotiated
    },
}

# Webhook event types we act on.
EVENT_SUBSCRIPTION_CREATED = "subscription.created"
EVENT_SUBSCRIPTION_UPDATED = "subscription.updated"
EVENT_SUBSCRIPTION_DELETED = "subscription.deleted"
EVENT_PAYMENT_SUCCEEDED = "payment.succeeded"
EVENT_PAYMENT_FAILED = "payment.failed"
EVENT_CHECKOUT_COMPLETED = "checkout.session.completed"


@dataclass(frozen=True)
class DodoConfig:
    api_key: str = field(
        default_factory=lambda: os.getenv("DODO_API_KEY", "").strip()
    )
    environment: str = field(
        default_factory=lambda: os.getenv("DODO_ENVIRONMENT", "test").strip()
    )
    webhook_secret: str = field(
        default_factory=lambda: os.getenv("DODO_WEBHOOK_SECRET", "").strip()
    )
    base_url: str = field(
        default_factory=lambda: os.getenv(
            "DODO_BASE_URL", DEFAULT_DODO_BASE_URL
        ).strip().rstrip("/")
    )
    public_url: str = field(
        default_factory=lambda: os.getenv(
            "CONTEXTSMESH_BASE_URL", "http://localhost:8000"
        ).strip().rstrip("/")
    )
    # Header Dodo uses to sign webhooks; your dashboard may use a different
    # name (e.g. svix-signature). Set DODO_SIGNATURE_HEADER to match.
    signature_header: str = field(
        default_factory=lambda: os.getenv(
            "DODO_SIGNATURE_HEADER", "Dodo-Signature"
        ).strip()
    )

    @property
    def is_live(self) -> bool:
        return self.environment == "live"

    @property
    def headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }


class DodoError(RuntimeError):
    """Raised when the Dodo Payments API returns an error."""


class DodoClient:
    """Thin client over the Dodo Payments REST API."""

    def __init__(self, config: DodoConfig | None = None):
        self.config = config or DodoConfig()
        self.http = httpx.Client(timeout=30)

    def close(self) -> None:
        self.http.close()

    # ---------------------------------------------------------------- customers

    def _customers_list(self) -> list[dict[str, Any]]:
        resp = self.http.get(
            f"{self.config.base_url}/v1/customers", headers=self.config.headers
        )
        if resp.status_code != 200:
            raise DodoError(
                f"list customers failed: HTTP {resp.status_code}: {resp.text[:300]}"
            )
        data = resp.json()
        return data.get("data") or data.get("customers") or []

    def find_customer_by_email(self, email: str) -> dict[str, Any] | None:
        """Look up a Dodo customer by email. Returns None when not found."""
        for c in self._customers_list():
            if c.get("email") == email:
                return c
        return None

    def create_customer(self, email: str, name: str | None = None) -> dict[str, Any]:
        body: dict[str, Any] = {"email": email}
        if name:
            body["name"] = name
        try:
            resp = self.http.post(
                f"{self.config.base_url}/v1/customers",
                headers=self.config.headers,
                json=body,
            )
        except httpx.HTTPError as exc:
            raise DodoError(f"failed to create customer: {exc}") from exc
        if resp.status_code not in (200, 201):
            raise DodoError(
                f"create customer failed: HTTP {resp.status_code}: {resp.text[:300]}"
            )
        return resp.json()

    def ensure_customer(self, email: str, name: str | None = None) -> dict[str, Any]:
        customer = self.find_customer_by_email(email)
        if customer:
            return customer
        return self.create_customer(email, name)

    # ---------------------------------------------------------------- checkout

    def create_checkout_session(
        self,
        customer_email: str,
        price_id: str,
        *,
        success_url: str | None = None,
        cancel_url: str | None = None,
        metadata: dict[str, str] | None = None,
    ) -> dict[str, Any]:
        """Create a Dodo checkout session; returns its payload incl. checkout_url."""
        if not price_id:
            raise DodoError("no Dodo price ID configured for this tier")
        customer = self.ensure_customer(customer_email)

        body: dict[str, Any] = {
            "customer_id": customer["id"],
            "line_items": [{"price_id": price_id, "quantity": 1}],
            "success_url": success_url
            or f"{self.config.public_url}/payments/success",
            "cancel_url": cancel_url or f"{self.config.public_url}/payments/cancel",
            "metadata": metadata or {},
        }
        try:
            resp = self.http.post(
                f"{self.config.base_url}/v1/checkout/sessions",
                headers=self.config.headers,
                json=body,
            )
        except httpx.HTTPError as exc:
            raise DodoError(f"failed to create checkout session: {exc}") from exc
        if resp.status_code not in (200, 201):
            raise DodoError(
                f"create checkout session failed: HTTP {resp.status_code}: "
                f"{resp.text[:300]}"
            )
        return resp.json()

    # ---------------------------------------------------------- customer portal

    def create_portal_session(
        self, customer_id: str, *, return_url: str | None = None
    ) -> dict[str, Any]:
        """Create a Dodo customer portal session so the customer can manage billing."""
        body: dict[str, Any] = {"customer_id": customer_id}
        if return_url:
            body["return_url"] = return_url
        try:
            resp = self.http.post(
                f"{self.config.base_url}/v1/customer-portal/sessions",
                headers=self.config.headers,
                json=body,
            )
        except httpx.HTTPError as exc:
            raise DodoError(f"failed to create portal session: {exc}") from exc
        if resp.status_code not in (200, 201):
            raise DodoError(
                f"create portal session failed: HTTP {resp.status_code}: "
                f"{resp.text[:300]}"
            )
        return resp.json()

    # --------------------------------------------------------------- webhooks

    @staticmethod
    def verify_signature(
        payload: bytes, signature: str | None, secret: str, header: str
    ) -> bool:
        """Verify a Dodo webhook signature.

        Dodo signs webhooks with HMAC-SHA256 over the raw body. Supports the
        ``t=timestamp,v1=hex`` shape (Svix-style / standard webhooks) as well as
        a raw hex signature. Match the scheme you configured in your Dodo
        dashboard (set DODO_SIGNATURE_HEADER accordingly).
        """
        if not signature or not secret:
            return False

        # "t=...,v1=..." shape.
        try:
            parts: dict[str, str] = {}
            for part in signature.split(","):
                if "=" in part:
                    k, v = part.split("=", 1)
                    parts[k.strip()] = v.strip()
            timestamp = parts.get("t")
            scheme = parts.get("v1") or parts.get("1")
            if timestamp and scheme:
                expected = hmac.new(
                    secret.encode(),
                    f"{timestamp}.{payload.decode('utf-8', 'replace')}".encode(),
                    hashlib.sha256,
                ).hexdigest()
                return hmac.compare_digest(expected, scheme)
        except Exception:
            pass

        # Fallback: raw HMAC hex compare.
        expected = hmac.new(secret.encode(), payload, hashlib.sha256).hexdigest()
        return hmac.compare_digest(expected, signature)


# ------------------------------------------------------------------ store

@dataclass
class SubscriptionRecord:
    customer_email: str
    customer_id: str
    tier: str
    status: str  # active, past_due, canceled, incomplete, trialing
    dodo_subscription_id: str | None = None
    checkout_session_id: str | None = None
    resolutions_this_month: int = 0
    created_at: str = ""
    updated_at: str = ""
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        if not self.created_at:
            self.created_at = now
        if not self.updated_at:
            self.updated_at = now

    def to_dict(self) -> dict[str, Any]:
        return {
            "customer_email": self.customer_email,
            "customer_id": self.customer_id,
            "tier": self.tier,
            "status": self.status,
            "dodo_subscription_id": self.dodo_subscription_id,
            "checkout_session_id": self.checkout_session_id,
            "resolutions_this_month": self.resolutions_this_month,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "SubscriptionRecord":
        return cls(
            customer_email=data["customer_email"],
            customer_id=data["customer_id"],
            tier=data["tier"],
            status=data["status"],
            dodo_subscription_id=data.get("dodo_subscription_id"),
            checkout_session_id=data.get("checkout_session_id"),
            resolutions_this_month=data.get("resolutions_this_month", 0),
            created_at=data.get("created_at", ""),
            updated_at=data.get("updated_at", ""),
            metadata=data.get("metadata") or {},
        )


class SubscriptionStore:
    """File-backed subscription ledger (one JSON object per line)."""

    def __init__(self, path: Path | str = SUBSCRIPTIONS_PATH):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()
        self._by_email: dict[str, SubscriptionRecord] = {}
        self._by_customer_id: dict[str, SubscriptionRecord] = {}
        self._load()

    def _load(self) -> None:
        if not self.path.is_file():
            return
        with self.path.open("r", encoding="utf-8") as fh:
            for line in fh:
                line = line.strip()
                if not line:
                    continue
                try:
                    rec = SubscriptionRecord.from_dict(json.loads(line))
                    self._by_email[rec.customer_email] = rec
                    if rec.customer_id:
                        self._by_customer_id[rec.customer_id] = rec
                except (json.JSONDecodeError, KeyError):
                    continue

    def _append(self, rec: SubscriptionRecord) -> None:
        with self.path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(rec.to_dict(), ensure_ascii=False) + "\n")

    def get_by_email(self, customer_email: str) -> SubscriptionRecord | None:
        with self._lock:
            return self._by_email.get(customer_email)

    def get_by_customer_id(self, customer_id: str) -> SubscriptionRecord | None:
        with self._lock:
            return self._by_customer_id.get(customer_id)

    def upsert(self, rec: SubscriptionRecord) -> None:
        with self._lock:
            self._by_email[rec.customer_email] = rec
            if rec.customer_id:
                self._by_customer_id[rec.customer_id] = rec
            self._append(rec)

    def list_all(self) -> list[SubscriptionRecord]:
        with self._lock:
            # latest record per email wins
            latest: dict[str, SubscriptionRecord] = {}
            for rec in self._by_email.values():
                latest[rec.customer_email] = rec
            return list(latest.values())


# ----------------------------------------------------------------- singletons

_dodo_client: DodoClient | None = None
_subscription_store: SubscriptionStore | None = None


def dodo_client() -> DodoClient:
    global _dodo_client
    if _dodo_client is None:
        _dodo_client = DodoClient()
    return _dodo_client


def subscription_store() -> SubscriptionStore:
    global _subscription_store
    if _subscription_store is None:
        _subscription_store = SubscriptionStore()
    return _subscription_store


# ------------------------------------------------------------ entitlement

FREE_TIER = "free"
PAID_TIERS = {"team", "enterprise"}


def entitlement_for(customer_email: str) -> dict[str, Any]:
    """Return the customer's current entitlement.

    Returns:
        {"allowed": bool, "tier": str, "status": str, "reason": str|None,
         "resolutions_this_month": int, "monthly_limit": int|None}
    """
    store = subscription_store()
    rec = store.get_by_email(customer_email)
    tier = rec.tier if rec else FREE_TIER
    status = rec.status if rec else "none"
    tier_info = TIERS.get(tier, TIERS[FREE_TIER])
    limit = tier_info.get("monthly_resolution_limit")

    if tier in PAID_TIERS and status in {"active", "trialing"}:
        return {
            "allowed": True,
            "tier": tier,
            "status": status,
            "reason": None,
            "resolutions_this_month": rec.resolutions_this_month if rec else 0,
            "monthly_limit": limit,
        }

    if tier == FREE_TIER:
        used = rec.resolutions_this_month if rec else 0
        if limit is not None and used >= limit:
            return {
                "allowed": False,
                "tier": tier,
                "status": status,
                "reason": "free_monthly_limit_reached",
                "resolutions_this_month": used,
                "monthly_limit": limit,
            }
        return {
            "allowed": True,
            "tier": tier,
            "status": status,
            "reason": None,
            "resolutions_this_month": used,
            "monthly_limit": limit,
        }

    return {
        "allowed": False,
        "tier": tier,
        "status": status,
        "reason": "subscription_not_active",
        "resolutions_this_month": rec.resolutions_this_month if rec else 0,
        "monthly_limit": limit,
    }


def record_resolution(customer_email: str, count: int = 1) -> None:
    """Increment a customer's monthly resolution counter (best effort)."""
    store = subscription_store()
    rec = store.get_by_email(customer_email)
    if rec is None:
        rec = SubscriptionRecord(
            customer_email=customer_email,
            customer_id="",
            tier=FREE_TIER,
            status="none",
        )
    rec.resolutions_this_month = (rec.resolutions_this_month or 0) + count
    store.upsert(rec)
