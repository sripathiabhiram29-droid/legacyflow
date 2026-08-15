"""Valid domain answers returned separately from technical replay failures."""

from enum import StrEnum

from pydantic import BaseModel, ConfigDict, Field


class BusinessOutcomeCode(StrEnum):
    MEMBER_NOT_FOUND = "MEMBER_NOT_FOUND"
    PERMISSION_DENIED = "PERMISSION_DENIED"


class BusinessOutcome(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    code: BusinessOutcomeCode
    message: str = Field(min_length=1, max_length=500)
