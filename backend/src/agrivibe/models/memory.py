"""Bodies for GET and DELETE /memory/{user_id}."""

from pydantic import BaseModel, Field


class FarmerMemory(BaseModel):
    """What AgriVibe has saved about one farmer."""

    user_id: str
    facts: dict[str, str] | None = Field(
        description="field_id, variety, sowing_date and updated_at, as saved. None when nothing is saved."
    )


class ForgetResponse(BaseModel):
    """What was deleted for one farmer."""

    user_id: str
    deleted_facts: bool = Field(description="True if saved facts were found and deleted.")
    deleted_threads: int = Field(description="How many of the farmer's conversations were deleted.")
