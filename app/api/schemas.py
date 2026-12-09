"""Pydantic request/response schemas for the JARVIS API."""

from typing import Any, Dict, List, Optional

from pydantic import BaseModel, Field


class ChatRequest(BaseModel):
    """POST /chat payload."""

    message: str = Field(..., min_length=1, max_length=4000, description="User message")


class ToolCallOut(BaseModel):
    """One executed tool call included in the chat response."""

    name: str
    arguments: Dict[str, Any] = Field(default_factory=dict)
    result: Any = None


class ChatResponse(BaseModel):
    """POST /chat response."""

    reply: str
    intent: str = "chat"
    entities: Dict[str, Any] = Field(default_factory=dict)
    tool_calls: List[ToolCallOut] = Field(default_factory=list)
    needs_confirmation: bool = False
    confirmation: Optional[Dict[str, Any]] = None
    timestamp: str


class HealthResponse(BaseModel):
    """GET /health payload."""

    status: str
    ai_configured: bool
    version: str
