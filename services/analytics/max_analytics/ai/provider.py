"""The contract a language model must meet, and the Claude implementation.

The rest of MAX sees only `LlmProvider`. To use another vendor, implement it and return the
new class from `build_llm`.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Literal, Protocol

import anthropic

from ..config import Settings

log = logging.getLogger("max_analytics.ai")


class AiError(Exception):
    """The model couldn't answer. The message is safe to show: no keys, no response bodies."""


@dataclass(frozen=True)
class ToolCall:
    id: str
    name: str
    input: dict


@dataclass(frozen=True)
class ToolResult:
    call_id: str
    content: str
    is_error: bool = False


@dataclass(frozen=True)
class Reply:
    """One model answer: final text, or tool calls to run first."""

    text: str
    tool_calls: list[ToolCall]
    stop: Literal["done", "tools", "cut_off", "refused"]
    model: str
    input_tokens: int = 0
    output_tokens: int = 0
    raw: object = None  # the provider's own form, handed back unchanged on the next call


@dataclass(frozen=True)
class User:
    text: str


@dataclass(frozen=True)
class Results:
    items: list[ToolResult] = field(default_factory=list)


@dataclass(frozen=True)
class PastAnswer:
    text: str


Message = User | Results | Reply | PastAnswer


class LlmProvider(Protocol):
    label: str
    model: str

    @property
    def unavailable_reason(self) -> str | None: ...

    def reply(self, system: str, tools: list[dict], messages: list[Message], allow_tools: bool = True) -> Reply: ...


class ClaudeProvider:
    label = "Claude (Anthropic)"

    def __init__(self, settings: Settings, http_client: object | None = None) -> None:
        self.model = settings.ai_model
        self._effort = settings.ai_effort
        key = settings.anthropic_api_key.get_secret_value() if settings.anthropic_api_key else ""
        # Only the key from MAX's own settings is used. Without one, the SDK would pick up any
        # Anthropic sign-in on this PC and bill it without the owner having chosen that.
        self._client = (
            anthropic.Anthropic(
                api_key=key,
                base_url="https://api.anthropic.com",  # an environment variable must not redirect the key
                timeout=180,
                max_retries=2,
                http_client=http_client,  # type: ignore[arg-type]
            )  # type: ignore[arg-type]
            if key
            else None
        )

    @property
    def unavailable_reason(self) -> str | None:
        return None if self._client else "needs an Anthropic API key (MAX_ANTHROPIC_API_KEY)"

    def reply(self, system: str, tools: list[dict], messages: list[Message], allow_tools: bool = True) -> Reply:
        if self._client is None:
            raise AiError("The assistant has no API key yet.")
        try:
            res = self._client.beta.messages.create(
                model=self.model,
                max_tokens=16000,
                system=system,
                tools=[{**t, "strict": True} for t in tools],  # type: ignore[misc]
                tool_choice={"type": "auto" if allow_tools else "none"},  # type: ignore[arg-type]
                messages=[_to_api(m) for m in messages],  # type: ignore[misc]
                output_config={"effort": self._effort},
                cache_control={"type": "ephemeral"},
                # if a safety filter declines a harmless question, another Claude model answers
                betas=["server-side-fallback-2026-07-01"],
                fallbacks="default",
            )
        except anthropic.AuthenticationError as e:
            raise AiError("Anthropic refused the API key. Check MAX_ANTHROPIC_API_KEY.") from e
        except anthropic.PermissionDeniedError as e:
            raise AiError("This API key isn't allowed to use the chosen AI model.") from e
        except anthropic.NotFoundError as e:
            raise AiError(f"The AI model {self.model} isn't available to this API key.") from e
        except anthropic.RateLimitError as e:
            raise AiError("The AI service's usage limit is reached. Try again later.") from e
        except anthropic.APIStatusError as e:
            log.warning("ai request failed", extra={"status": e.status_code, "error_type": e.type})
            if e.status_code == 402 or "credit balance" in str(e.message).lower():
                raise AiError("The Anthropic account has no credit left.") from e
            if e.status_code >= 500:
                raise AiError("The AI service is having problems. Try again in a few minutes.") from e
            raise AiError(f"The AI service rejected the request (error {e.status_code}).") from e
        except anthropic.APITimeoutError as e:
            raise AiError("The AI service took too long to answer. Try again.") from e
        except anthropic.APIConnectionError as e:
            raise AiError("Couldn't reach the AI service. Check your internet connection.") from e

        calls = [ToolCall(b.id, b.name, dict(b.input)) for b in res.content if b.type == "tool_use"]  # type: ignore[arg-type]
        stop = {"tool_use": "tools", "max_tokens": "cut_off", "refusal": "refused"}.get(res.stop_reason or "", "done")
        if res.stop_reason == "model_context_window_exceeded":
            stop = "cut_off"
        u = res.usage
        return Reply(
            text="\n\n".join(b.text for b in res.content if b.type == "text").strip(),
            tool_calls=calls,
            stop=stop,  # type: ignore[arg-type]
            model=res.model,
            input_tokens=u.input_tokens + (u.cache_read_input_tokens or 0) + (u.cache_creation_input_tokens or 0),
            output_tokens=u.output_tokens,
            raw=res.content,
        )


def _to_api(m: Message) -> dict:
    if isinstance(m, User):
        return {"role": "user", "content": m.text}
    if isinstance(m, PastAnswer):
        return {"role": "assistant", "content": m.text}
    if isinstance(m, Reply):
        return {"role": "assistant", "content": m.raw}
    return {
        "role": "user",
        "content": [
            {"type": "tool_result", "tool_use_id": r.call_id, "content": r.content, "is_error": r.is_error}
            for r in m.items
        ],
    }


def build_llm(settings: Settings) -> LlmProvider:
    return ClaudeProvider(settings)
