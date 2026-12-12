from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Path

from agrivibe.dependencies import get_memory_service
from agrivibe.models.chat import USER_ID_PATTERN
from agrivibe.models.memory import FarmerMemory, ForgetResponse
from agrivibe.service.memory import MemoryService, MemoryUnavailable

router = APIRouter(tags=["memory"])

Service = Annotated[MemoryService, Depends(get_memory_service)]
UserId = Annotated[str, Path(min_length=1, max_length=100, pattern=USER_ID_PATTERN, examples=["farmer-001"])]

UNAVAILABLE = "Memory is unavailable right now."


@router.get("/memory/{user_id}")
async def show_memory(user_id: UserId, service: Service) -> FarmerMemory:
    """The facts AgriVibe has saved about this farmer."""
    try:
        facts = await service.facts(user_id)
    except MemoryUnavailable as error:
        raise HTTPException(status_code=503, detail=UNAVAILABLE) from error
    return FarmerMemory(user_id=user_id, facts=facts)


@router.delete("/memory/{user_id}")
async def forget(user_id: UserId, service: Service) -> ForgetResponse:
    """Deletes this farmer's saved facts and conversations. Safe to repeat."""
    try:
        deleted_facts, deleted_threads = await service.forget(user_id)
    except MemoryUnavailable as error:
        raise HTTPException(status_code=503, detail=UNAVAILABLE) from error
    return ForgetResponse(user_id=user_id, deleted_facts=deleted_facts, deleted_threads=deleted_threads)
