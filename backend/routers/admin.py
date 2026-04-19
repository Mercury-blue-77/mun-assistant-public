from __future__ import annotations

from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException, status
from pydantic import BaseModel, Field

from config import get_settings
from services.session_store import (
    get_latest_context,
    get_session_detail,
    get_session_list,
    replace_context,
    update_bloc_position,
)


router = APIRouter(prefix="/admin", tags=["admin"])


class SessionContextPayload(BaseModel):
    committee_name: str = ""
    agenda_title: str = ""
    delegate_country_name: str = ""
    delegate_country_code: str = ""
    country_position: str = ""
    bloc_positions: dict[str, str] = Field(default_factory=dict)
    key_arguments: list[str] = Field(default_factory=list)
    preferred_tone: str = ""
    additional_context: str = ""


class BlocPositionPayload(BaseModel):
    country_or_bloc: str
    position: str


async def _require_api_key(x_api_key: str | None = Header(default=None)) -> None:
    settings = get_settings()
    if not settings.admin_api_key:
        return
    if x_api_key != settings.admin_api_key:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid admin API key.",
        )


@router.get("/context", dependencies=[Depends(_require_api_key)])
async def read_context() -> dict[str, Any]:
    return await get_latest_context()


@router.post("/context", dependencies=[Depends(_require_api_key)])
async def write_context(payload: SessionContextPayload) -> dict[str, Any]:
    return await replace_context(payload.model_dump())


@router.patch("/context/bloc", dependencies=[Depends(_require_api_key)])
async def patch_bloc_position(payload: BlocPositionPayload) -> dict[str, Any]:
    return await update_bloc_position(payload.country_or_bloc, payload.position)


@router.get("/sessions", dependencies=[Depends(_require_api_key)])
async def list_sessions() -> list[dict[str, Any]]:
    return await get_session_list()


@router.get("/sessions/{session_id}", dependencies=[Depends(_require_api_key)])
async def session_detail(session_id: str) -> dict[str, Any]:
    detail = await get_session_detail(session_id)
    if detail is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Session not found.")
    return detail
