"""Sending one push message: the payload encrypted for the browser (RFC 8291, aes128gcm, ``http_ece``) and signed
for its push service (RFC 8292 VAPID, ``py_vapid``), POSTed with httpx. pywebpush would pull aiohttp and six more
packages for the same two calls."""

from __future__ import annotations

import base64
import json
import os
import time
from dataclasses import dataclass
from typing import Any, Literal
from urllib.parse import urlsplit

import http_ece
import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from py_vapid import Vapid02

from partylinks.push.config import PushSettings

Outcome = Literal["sent", "gone", "failed"]
GONE = {404, 410}  # the subscription expired or the user revoked it: delete it


@dataclass(frozen=True)
class Target:
    endpoint: str
    p256dh: str
    auth: str


def b64decode(value: str) -> bytes:
    return base64.urlsafe_b64decode(value + "=" * (-len(value) % 4))


def b64encode(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode()


def allowed_endpoint(cfg: PushSettings, endpoint: str) -> bool:
    """An https URL on a known push service (``push.service_hosts`` or a subdomain), with no port or user."""
    parts = urlsplit(endpoint)
    host = (parts.hostname or "").lower()
    if parts.scheme != "https" or parts.port not in (None, 443) or parts.username or not host:
        return False
    return any(host == h or host.endswith("." + h) for h in cfg.service_hosts)


def generate_keys() -> tuple[str, str]:
    """A new VAPID key pair: (public key for ``push.vapid_public_key``, private key for the Railway variable)."""
    key = ec.generate_private_key(ec.SECP256R1())
    public = key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
    return b64encode(public), b64encode(key.private_numbers().private_value.to_bytes(32, "big"))


def encrypt(payload: bytes, target: Target) -> bytes:
    """The body a browser decrypts: a fresh server key and salt per message."""
    return http_ece.encrypt(
        payload, salt=os.urandom(16), private_key=ec.generate_private_key(ec.SECP256R1()),
        dh=b64decode(target.p256dh), auth_secret=b64decode(target.auth), version="aes128gcm",
    )  # fmt: skip


def vapid_header(cfg: PushSettings, endpoint: str) -> str:
    if cfg.vapid_private_key is None:
        raise ValueError("push.vapid_private_key is not set")
    parts = urlsplit(endpoint)
    vapid = Vapid02.from_raw(cfg.vapid_private_key.get_secret_value().encode())
    claims = {"aud": f"{parts.scheme}://{parts.netloc}", "exp": int(time.time()) + 12 * 3600, "sub": cfg.subject}
    return vapid.sign(claims)["Authorization"]


def send(cfg: PushSettings, target: Target, message: dict[str, Any], client: httpx.Client) -> Outcome:
    """One message to one browser. 404 / 410: the subscription is gone; any other refusal or a network error:
    failed (tried again with the next message). An endpoint off the push services is gone (never posted to)."""
    if not allowed_endpoint(cfg, target.endpoint):
        return "gone"
    body = encrypt(json.dumps(message, ensure_ascii=False).encode(), target)
    headers = {
        "Authorization": vapid_header(cfg, target.endpoint),
        "Content-Encoding": "aes128gcm",
        "Content-Type": "application/octet-stream",
        "TTL": str(cfg.ttl_seconds),
        "Urgency": "normal",
    }
    try:
        response = client.post(target.endpoint, content=body, headers=headers, timeout=cfg.timeout_seconds)
    except httpx.HTTPError:
        return "failed"
    if response.status_code in GONE:
        return "gone"
    return "sent" if response.is_success else "failed"
