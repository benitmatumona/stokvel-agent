from enum import Enum
from typing import Any

from pydantic import BaseModel, Field


class IntentType(str, Enum):
    GREETING = "GREETING"
    APP_HELP = "APP_HELP"
    GENERAL_QUESTION = "GENERAL_QUESTION"
    GET_DRAFT = "GET_DRAFT"
    UPDATE_STOKVEL = "UPDATE_STOKVEL"
    CONTINUE_WORKFLOW = "CONTINUE_WORKFLOW"
    UI_ACTION = "UI_ACTION"
    UNKNOWN = "UNKNOWN"


class IntentResult(BaseModel):
    intent: IntentType

    confidence: float = Field(
        ge=0.0,
        le=1.0,
        description="The model's confidence in its intent classification.",
    )

    arguments: dict[str, Any] = Field(default_factory=dict)
