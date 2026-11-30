from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field

from agent.spec import GroupSpec


class SessionState(str, Enum):
    DRAFTING = "drafting"
    AWAITING_APPROVAL = "awaiting_approval"
    APPROVED = "approved"
    DEPLOYED = "deployed"


class ConversationMessage(BaseModel):
    role: Literal["user", "assistant"]
    content: str = Field(min_length=1, max_length=4000)


class AgentSession(BaseModel):
    session_id: str
    state: SessionState = SessionState.DRAFTING
    spec: GroupSpec = Field(default_factory=GroupSpec)
    conversation_history: list[ConversationMessage] = Field(
        default_factory=list
    )
    explicit_approval: bool = False
    # Rules hash of the summary the person last saw. Lets "I approve" count after a
    # declined review, but only if nothing has changed since they saw it.
    reviewed_hash: str | None = None
    tests_passed: bool = False
    tests_rules_hash: str | None = None
    test_report: dict | None = None
    deployment: dict | None = None

    @property
    def can_deploy(self) -> bool:
        return (
            self.state == SessionState.APPROVED
            and self.deployment is None
            and self.explicit_approval
            and self.tests_passed
            and self.tests_rules_hash == self.spec.rules_hash()
            and self.spec.is_complete
        )
