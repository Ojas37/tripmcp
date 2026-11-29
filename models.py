"""
Pydantic models for TripPilot — response envelopes, budget info, and tool inputs.
"""

from typing import Any, Optional
from pydantic import BaseModel, Field


# ── Budget Info ──────────────────────────────────────────────────────

class BudgetInfo(BaseModel):
    """Budget status included in every response."""
    total: int = Field(description="Total trip budget in rupees")
    spent: int = Field(description="Total amount spent so far")
    remaining: int = Field(description="Budget remaining (total - spent)")
    over_budget: bool = Field(description="True if spent exceeds total")
    reconciliation: str = Field(description="Human-readable equation, e.g. '₹60,000 = ₹41,300 + ₹18,700'")
    balanced: bool = Field(description="True if the independent cross-check passes")


# ── Response Envelope ────────────────────────────────────────────────

class ResponseEnvelope(BaseModel):
    """Standard response format for every tool."""
    ok: bool = Field(description="True if the operation succeeded")
    message: str = Field(description="Human-readable summary of what happened")
    data: Optional[Any] = Field(default=None, description="Tool-specific result data")
    budget: Optional[BudgetInfo] = Field(default=None, description="Current budget status (null for tools without a trip)")
    warnings: list[str] = Field(default_factory=list, description="Any warnings to surface to the user")
    next_hint: str = Field(default="", description="Suggested next action for the AI")

    # Error-specific fields
    error_code: Optional[str] = Field(default=None, description="Machine-readable error code (only on failure)")


# ── Convenience Constructors ─────────────────────────────────────────

def success_response(
    message: str,
    data: Any = None,
    budget: Optional[BudgetInfo] = None,
    warnings: Optional[list[str]] = None,
    next_hint: str = "",
) -> dict:
    """Build a successful response dict."""
    return ResponseEnvelope(
        ok=True,
        message=message,
        data=data,
        budget=budget,
        warnings=warnings or [],
        next_hint=next_hint,
    ).model_dump()


def error_response(
    error_code: str,
    message: str,
    budget: Optional[BudgetInfo] = None,
    warnings: Optional[list[str]] = None,
    next_hint: str = "",
) -> dict:
    """Build an error response dict."""
    return ResponseEnvelope(
        ok=False,
        message=message,
        data=None,
        budget=budget,
        warnings=warnings or [],
        next_hint=next_hint,
        error_code=error_code,
    ).model_dump()
