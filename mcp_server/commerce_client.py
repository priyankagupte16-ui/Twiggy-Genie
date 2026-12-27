"""HTTP client that proxies MCP tools to the Twiggy Commerce FastAPI."""

from __future__ import annotations

import os
from typing import Any, Optional
from urllib.parse import quote

import httpx

DEFAULT_API_BASE = os.environ.get("TWIGGY_API_BASE", "http://127.0.0.1:8000")


def _safe_path_id(value: str, label: str = "id") -> str:
    """Validate and URL-encode path identifiers to prevent path traversal."""
    cleaned = (value or "").strip()
    if not cleaned or any(ch in cleaned for ch in ("/", "\\", "\x00", "?","#")) or ".." in cleaned:
        raise CommerceAPIError(
            f"Invalid {label}.",
            error="invalid_id",
            status_code=400,
        )
    return quote(cleaned, safe="")


class CommerceAPIError(Exception):
    """Structured error from the commerce API (or transport)."""

    def __init__(
        self,
        message: str,
        *,
        error: str = "commerce_error",
        status_code: int = 500,
        details: Any = None,
    ):
        super().__init__(message)
        self.message = message
        self.error = error
        self.status_code = status_code
        self.details = details

    def as_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "ok": False,
            "error": self.error,
            "message": self.message,
            "status_code": self.status_code,
        }
        if self.details is not None:
            payload["details"] = self.details
        return payload


class CommerceClient:
    """Thin async HTTP wrapper around the existing FastAPI commerce API."""

    def __init__(
        self,
        base_url: str = DEFAULT_API_BASE,
        client: Optional[httpx.AsyncClient] = None,
    ):
        self.base_url = base_url.rstrip("/")
        self._client = client
        self._owns_client = client is None

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(base_url=self.base_url, timeout=30.0)
            self._owns_client = True
        return self._client

    async def aclose(self) -> None:
        if self._client is not None and self._owns_client:
            await self._client.aclose()
            self._client = None

    async def request(
        self,
        method: str,
        path: str,
        token: str,
        *,
        params: Optional[dict[str, Any]] = None,
        json_body: Optional[dict[str, Any]] = None,
    ) -> Any:
        client = await self._get_client()
        headers = {"Authorization": f"Bearer {token}"}
        # Drop None query params
        clean_params = None
        if params:
            clean_params = {k: v for k, v in params.items() if v is not None}

        try:
            response = await client.request(
                method,
                path,
                headers=headers,
                params=clean_params,
                json=json_body,
            )
        except httpx.HTTPError as exc:
            raise CommerceAPIError(
                f"Failed to reach commerce API at {self.base_url}: {exc}",
                error="api_unreachable",
                status_code=503,
            ) from exc

        if response.status_code >= 400:
            detail: Any
            try:
                body = response.json()
                detail = body.get("detail", body)
            except Exception:
                detail = response.text

            if isinstance(detail, dict):
                error = str(detail.get("error") or "http_error")
                message = str(detail.get("message") or detail)
                # Treat single-use / stale confirmations as expired for agents.
                if error in ("confirmation_used", "stale_confirmation", "invalid_confirmation"):
                    if error == "confirmation_used":
                        message = (
                            "Confirmation ID is expired (already used). "
                            "Call preview_order again for a fresh confirmation_id."
                        )
                    elif error == "stale_confirmation":
                        message = (
                            "Confirmation ID is expired (cart changed since preview). "
                            "Call preview_order again for a fresh confirmation_id."
                        )
                normalized_error = (
                    "confirmation_expired"
                    if error in ("confirmation_used", "stale_confirmation")
                    else error
                )
                raise CommerceAPIError(
                    message,
                    error=normalized_error,
                    status_code=response.status_code,
                    details=detail,
                )

            raise CommerceAPIError(
                str(detail),
                error="http_error",
                status_code=response.status_code,
                details=detail,
            )

        if response.status_code == 204:
            return None
        return response.json()

    # ---- typed helpers -------------------------------------------------

    async def search_restaurants(self, token: str, **params: Any) -> Any:
        return await self.request("GET", "/api/restaurants", token, params=params)

    async def get_menu(
        self, token: str, restaurant_id: str, respect_profile: bool = False
    ) -> Any:
        safe_id = _safe_path_id(restaurant_id, "restaurant_id")
        return await self.request(
            "GET",
            f"/api/restaurants/{safe_id}/menu",
            token,
            params={"respect_profile": respect_profile},
        )

    async def add_to_cart(self, token: str, dish_id: str, quantity: int = 1) -> Any:
        return await self.request(
            "POST",
            "/api/cart/items",
            token,
            json_body={"dish_id": dish_id, "quantity": quantity},
        )

    async def view_cart(self, token: str) -> Any:
        return await self.request("GET", "/api/cart", token)

    async def preview_order(self, token: str) -> Any:
        return await self.request("POST", "/api/orders/preview", token)

    async def place_order(
        self,
        token: str,
        confirmation_id: str,
        high_value_confirmed: bool = False,
    ) -> Any:
        return await self.request(
            "POST",
            "/api/orders",
            token,
            json_body={
                "confirmation_id": confirmation_id,
                "high_value_confirmed": high_value_confirmed,
            },
        )

    async def track_order(self, token: str, order_id: str) -> Any:
        safe_id = _safe_path_id(order_id, "order_id")
        return await self.request("GET", f"/api/orders/{safe_id}", token)

    async def cancel_order(self, token: str, order_id: str) -> Any:
        safe_id = _safe_path_id(order_id, "order_id")
        return await self.request("POST", f"/api/orders/{safe_id}/cancel", token)


# Process-wide client (overridable in tests).
commerce = CommerceClient()


def set_commerce_client(client: CommerceClient) -> None:
    global commerce
    commerce = client
