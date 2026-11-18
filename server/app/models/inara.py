"""Models for the Inara batch push endpoint."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, ConfigDict, Field


class InaraCredentials(BaseModel):
    api_key: str = Field(min_length=1, max_length=512)
    commander_name: str = Field(min_length=1, max_length=128)
    commander_frontier_id: str = Field(min_length=1, max_length=128)


class InaraEvent(BaseModel):
    model_config = ConfigDict(extra="allow")

    eventName: str = Field(min_length=1, max_length=128)
    eventTimestamp: str = Field(min_length=1, max_length=64)
    eventData: dict[str, Any] = Field(default_factory=dict)


class InaraPushRequest(BaseModel):
    credentials: InaraCredentials | None = None
    events: list[InaraEvent] = Field(min_length=1, max_length=500)


class InaraPushResponse(BaseModel):
    accepted_events: int
    batches: int
    responses: list[dict[str, Any]]
