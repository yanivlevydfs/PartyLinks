"""``push:`` in settings.yaml; the VAPID private key from the environment only (PARTYLINKS_PUSH__VAPID_PRIVATE_KEY)."""

from __future__ import annotations

from pydantic import BaseModel, Field, SecretStr


class PushSettings(BaseModel):
    enabled: bool = True  # also needs both keys: without them nothing subscribes or sends
    vapid_public_key: str = ""  # base64url, uncompressed P-256 point (87 characters): the browser subscribes with it
    vapid_private_key: SecretStr | None = None  # base64url raw P-256 scalar (43 characters); Railway variable only
    subject: str = "https://spotx.fun"  # the VAPID "sub": who push services contact about this sender
    ttl_seconds: int = Field(12 * 3600, ge=60, le=28 * 86400)  # a phone that is off gets it within this time
    max_age_hours: int = Field(36, ge=1, le=168)  # older matches never go (a day of mourning holds them ~25 h)
    max_subscriptions: int = Field(10, ge=1, le=50)  # browsers per user; the oldest goes when a new one comes
    timeout_seconds: float = Field(10, gt=0, le=60)
    # The browser gives the endpoint: only https URLs on these push services (or their subdomains) are taken, so
    # the server never posts to an address a visitor chose (Chrome / Edge / Android, Firefox, Safari / iPhone, the
    # old Edge's Windows service).
    service_hosts: list[str] = Field(
        default_factory=lambda: [
            "fcm.googleapis.com", "push.services.mozilla.com", "push.apple.com", "notify.windows.com",
        ]
    )  # fmt: skip

    @property
    def ready(self) -> bool:
        return self.enabled and bool(self.vapid_public_key) and self.vapid_private_key is not None
