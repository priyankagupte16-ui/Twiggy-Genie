"""Structured schemas for the Twiggy Genie AI Agent."""

from __future__ import annotations

import json
from typing import Any, Optional

from pydantic import BaseModel, Field


class UserProfile(BaseModel):
    """Authenticated user's dietary and ordering preferences."""

    diet: str = "veg"
    allergens: list[str] = Field(default_factory=list)
    city: str = "Bengaluru"
    budget: Optional[int] = Field(default=None, ge=0)


class ToolCallRecord(BaseModel):
    """Structured record of one MCP tool invocation (or safety-blocked attempt)."""

    name: str
    arguments: dict[str, Any] = Field(default_factory=dict)
    result: dict[str, Any] = Field(default_factory=dict)
    ok: bool = True
    error: Optional[str] = None
    blocked: bool = False
    duration_ms: float = 0.0

    def to_display_dict(self) -> dict[str, Any]:
        return {
            "tool": self.name,
            "arguments": self.arguments,
            "ok": self.ok,
            "blocked": self.blocked,
            "error": self.error,
            "duration_ms": round(self.duration_ms, 1),
            "result": self.result,
        }


class ConfirmationState(BaseModel):
    """Tracks pending order preview confirmation state across conversation turns."""

    confirmation_id: Optional[str] = None
    preview_shown_turn: Optional[int] = None
    total: Optional[int] = None
    delivery_eta_minutes: Optional[int] = None
    restaurant_ids: list[str] = Field(default_factory=list)
    items: list[dict[str, Any]] = Field(default_factory=list)
    requires_high_value_confirm: bool = False
    high_value_threshold: int = 2000

    def clear(self) -> None:
        self.confirmation_id = None
        self.preview_shown_turn = None
        self.total = None
        self.delivery_eta_minutes = None
        self.restaurant_ids = []
        self.items = []
        self.requires_high_value_confirm = False

    def record_preview(self, preview: dict[str, Any], turn: int) -> None:
        self.confirmation_id = str(preview.get("confirmation_id") or "") or None
        self.preview_shown_turn = turn if self.confirmation_id else None
        self.total = preview.get("total")
        self.delivery_eta_minutes = preview.get("delivery_eta_minutes")
        self.restaurant_ids = list(preview.get("restaurant_ids") or [])
        self.items = list(preview.get("items") or [])
        self.high_value_threshold = int(preview.get("high_value_threshold", 2000))
        self.requires_high_value_confirm = bool(preview.get("requires_high_value_confirm", False)) or (
            self.total is not None and self.total > self.high_value_threshold
        )

    def summary(self) -> Optional[dict[str, Any]]:
        if not self.confirmation_id:
            return None
        return {
            "confirmation_id": self.confirmation_id,
            "total": self.total,
            "delivery_eta_minutes": self.delivery_eta_minutes,
            "restaurant_ids": self.restaurant_ids,
            "item_count": sum(int(i.get("quantity", 1)) for i in self.items),
            "requires_high_value_confirm": self.requires_high_value_confirm,
            "high_value_threshold": self.high_value_threshold,
        }


class AgentTurnResult(BaseModel):
    """Structured result returned for one user message."""

    reply: str
    tool_calls: list[ToolCallRecord] = Field(default_factory=list)
    error: Optional[str] = None
    error_code: Optional[str] = None
    pending_confirmation: Optional[dict[str, Any]] = None
    iterations: int = 0

    def format_trace(self) -> str:
        """Render tool calls and results as readable structured JSON blocks."""
        if not self.tool_calls:
            return ""
        lines: list[str] = []
        for idx, tc in enumerate(self.tool_calls, start=1):
            status = "BLOCKED" if tc.blocked else ("OK" if tc.ok else "ERROR")
            lines.append(
                f"  [{idx}] {tc.name} ({status}, {tc.duration_ms:.1f}ms)"
            )
            lines.append(f"      args:   {json.dumps(tc.arguments, ensure_ascii=False)}")
            lines.append(f"      result: {json.dumps(tc.result, ensure_ascii=False)}")
        return "\n".join(lines)
