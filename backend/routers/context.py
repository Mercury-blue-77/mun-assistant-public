from __future__ import annotations

from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel, Field

from services.session_store import get_latest_context, replace_context, update_context


router = APIRouter(tags=["context"])


class PublicSessionContextPayload(BaseModel):
    committee_name: str = ""
    agenda_title: str = ""
    delegate_country_name: str = ""
    delegate_country_code: str = ""
    country_position: str = ""
    bloc_positions: dict[str, str] = Field(default_factory=dict)
    key_arguments: list[str] = Field(default_factory=list)
    preferred_tone: str = ""
    additional_context: str = ""


@router.get("/context")
async def read_context() -> dict[str, Any]:
    return await get_latest_context()


@router.put("/context")
async def write_context(payload: PublicSessionContextPayload) -> dict[str, Any]:
    return await replace_context(payload.model_dump())


@router.patch("/context")
async def patch_context(payload: dict[str, Any]) -> dict[str, Any]:
    return await update_context(payload)
