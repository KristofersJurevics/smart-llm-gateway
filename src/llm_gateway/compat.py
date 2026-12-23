"""Explicit, bounded subset of the OpenAI chat-completions request format."""
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator


class StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid")


class Message(StrictModel):
    role: Literal["system", "user", "assistant"]
    content: str = Field(min_length=1, max_length=4000)


class ResponseFormat(StrictModel):
    type: Literal["text", "json_object"]


class ChatRequest(StrictModel):
    model: Literal["auto"]
    messages: list[Message] = Field(min_length=1, max_length=32)
    max_tokens: int | None = Field(default=None, ge=1, le=512, strict=True)
    max_completion_tokens: int | None = Field(default=None, ge=1, le=512, strict=True)
    stream: Literal[False] = False
    response_format: ResponseFormat | None = None

    @model_validator(mode="after")
    def validate_history(self):
        if self.max_tokens is not None and self.max_completion_tokens is not None:
            raise ValueError("Specify only one token-limit field")
        if self.messages[-1].role != "user" or any(m.role == "system" for m in self.messages[1:]):
            raise ValueError("Only an optional leading system message and a final user message are supported")
        if any(not m.content.strip() for m in self.messages) or sum(len(m.content) for m in self.messages)>4000:
            raise ValueError("Chat history must contain 1–4000 nonblank characters")
        return self
