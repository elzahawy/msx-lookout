"""Chat with the assistant, and the user's decision journal. Everything here is private to the
signed-in user; someone else's id looks exactly like one that doesn't exist."""

from __future__ import annotations

from datetime import timedelta

from fastapi import APIRouter, Depends, Query, Request
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from ...ai.assistant import Assistant
from ...deps import get_db, get_meta, get_user
from ...errors import AppError
from ...market.views import iso
from ...models import ChatMessage, Conversation, JournalEntry, User
from ...models.base import utcnow
from ...quant.overview import overview_symbols
from ...services.audit import RequestMeta
from ...services.user_data import normalize_symbol

router = APIRouter(tags=["assistant"], dependencies=[Depends(get_user)])
MAX_JOURNAL = 2000


def get_assistant(request: Request) -> Assistant:
    return request.app.state.assistant


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class AskIn(Strict):
    question: str = Field(min_length=1, max_length=2000)
    conversation_id: str | None = Field(default=None, max_length=32)


class JournalIn(Strict):
    title: str = Field(min_length=1, max_length=120)
    body: str = Field(min_length=1, max_length=10_000)
    symbol: str | None = Field(default=None, max_length=40)
    message_id: int | None = None


def _own_conversation(db: Session, user: User, conversation_id: str) -> Conversation:
    conv = db.scalar(select(Conversation).where(Conversation.id == conversation_id, Conversation.user_id == user.id))
    if conv is None:
        raise AppError(404, "not_found", "conversation not found")
    return conv


def message_view(m: ChatMessage) -> dict:
    return {
        "id": m.id,
        "role": m.role,
        "status": m.status,
        "text": m.text,
        "evidence": m.evidence,
        "check": m.check,
        "model": m.model,
        "created_at": iso(m.created_at),
    }


@router.get("/assistant/status")
def status(user: User = Depends(get_user), a: Assistant = Depends(get_assistant)):
    problem = a.llm.unavailable_reason
    return {
        "available": problem is None,
        "problem": problem,
        "provider": a.llm.label,
        "model": a.llm.model,
        "questions_left_today": a.questions_left(user.id),
    }


@router.post("/assistant/ask")
def ask(
    body: AskIn,
    user: User = Depends(get_user),
    meta: RequestMeta = Depends(get_meta),
    db: Session = Depends(get_db, scope="function"),
    a: Assistant = Depends(get_assistant),
):
    """Can take up to a few minutes. If the model fails, the stored answer has status "failed"."""
    db.commit()  # free this request's connection; the model can take minutes
    conversation_id, message_id = a.ask(user.id, body.question, body.conversation_id, meta)
    answer = db.get(ChatMessage, message_id)
    if answer is None:  # the conversation was deleted in the meantime
        raise AppError(404, "not_found", "conversation not found")
    return {"conversation_id": conversation_id, "answer": message_view(answer)}


BRIEFING = "Market briefing"
BRIEFING_EVERY = timedelta(hours=4)
BRIEFING_QUESTION = (
    "Give me a short market briefing for today. Look up the analysis of each of these: {symbols}. "
    "For each, say in one or two plain sentences what the price has been doing and what to watch next, with "
    "the level that matters. Then sum up in one sentence. Mention any data that is out of date. "
    "Keep it under 200 words, with no tables; it will also be read aloud."
)


@router.post("/assistant/briefing")
def briefing(
    user: User = Depends(get_user),
    meta: RequestMeta = Depends(get_meta),
    db: Session = Depends(get_db, scope="function"),
    a: Assistant = Depends(get_assistant),
):
    """The AI's market briefing. Made at most once every 4 hours per user; otherwise the
    latest one is returned, so opening MAX often doesn't cost more."""
    recent = db.scalar(
        select(Conversation)
        .where(
            Conversation.user_id == user.id,
            Conversation.title.startswith(BRIEFING),
            Conversation.created_at > utcnow() - BRIEFING_EVERY,
        )
        .order_by(Conversation.created_at.desc())
        .limit(1)
    )
    if recent is not None:
        answer = db.scalar(
            select(ChatMessage)
            .where(ChatMessage.conversation_id == recent.id, ChatMessage.role == "assistant")
            .order_by(ChatMessage.id.desc())
            .limit(1)
        )
        if answer is not None and answer.status == "ok":
            return {"conversation_id": recent.id, "answer": message_view(answer), "cached": True}
    db.commit()  # free this request's connection; the model can take minutes
    symbols = overview_symbols(a.market, user.id)
    if not symbols:
        raise AppError(409, "no_markets", "MAX has no prices for any market yet")
    question = BRIEFING_QUESTION.format(symbols=", ".join(symbols))
    conversation_id, message_id = a.ask(
        user.id, question, None, meta, title=f"{BRIEFING} {utcnow():%Y-%m-%d %H:%M} UTC"
    )
    answer = db.get(ChatMessage, message_id)
    if answer is None:
        raise AppError(404, "not_found", "conversation not found")
    return {"conversation_id": conversation_id, "answer": message_view(answer), "cached": False}


@router.get("/assistant/conversations")
def conversations(user: User = Depends(get_user), db: Session = Depends(get_db, scope="function")):
    rows = db.scalars(
        select(Conversation).where(Conversation.user_id == user.id).order_by(Conversation.updated_at.desc()).limit(100)
    )
    return [{"id": c.id, "title": c.title, "updated_at": iso(c.updated_at)} for c in rows]


@router.get("/assistant/conversations/{conversation_id}")
def conversation(conversation_id: str, user: User = Depends(get_user), db: Session = Depends(get_db, scope="function")):
    conv = _own_conversation(db, user, conversation_id)
    rows = db.scalars(select(ChatMessage).where(ChatMessage.conversation_id == conv.id).order_by(ChatMessage.id))
    return {"id": conv.id, "title": conv.title, "messages": [message_view(m) for m in rows]}


@router.delete("/assistant/conversations/{conversation_id}")
def delete_conversation(
    conversation_id: str, user: User = Depends(get_user), db: Session = Depends(get_db, scope="function")
):
    db.delete(_own_conversation(db, user, conversation_id))
    return {"status": "deleted"}


# ---- journal -----------------------------------------------------------------------------
def journal_view(j: JournalEntry) -> dict:
    return {
        "id": j.id,
        "symbol": j.symbol,
        "title": j.title,
        "body": j.body,
        "message_id": j.message_id,
        "created_at": iso(j.created_at),
    }


@router.get("/journal")
def journal(
    limit: int = Query(default=100, ge=1, le=500),
    user: User = Depends(get_user),
    db: Session = Depends(get_db, scope="function"),
):
    rows = db.scalars(
        select(JournalEntry)
        .where(JournalEntry.user_id == user.id)
        .order_by(JournalEntry.created_at.desc())
        .limit(limit)
    )
    return [journal_view(j) for j in rows]


@router.post("/journal", status_code=201)
def add_journal(body: JournalIn, user: User = Depends(get_user), db: Session = Depends(get_db, scope="function")):
    count = db.scalar(select(func.count()).select_from(JournalEntry).where(JournalEntry.user_id == user.id))
    if (count or 0) >= MAX_JOURNAL:
        raise AppError(409, "limit_reached", f"a journal holds at most {MAX_JOURNAL} entries")
    if body.message_id is not None:
        mine = db.scalar(
            select(ChatMessage.id)
            .join(Conversation, Conversation.id == ChatMessage.conversation_id)
            .where(ChatMessage.id == body.message_id, Conversation.user_id == user.id)
        )
        if mine is None:
            raise AppError(404, "not_found", "answer not found")
    entry = JournalEntry(
        user_id=user.id,
        title=body.title.strip() or "Note",
        body=body.body,
        symbol=normalize_symbol(body.symbol) if body.symbol else None,
        message_id=body.message_id,
    )
    db.add(entry)
    db.flush()
    return journal_view(entry)


@router.delete("/journal/{entry_id}")
def delete_journal(entry_id: str, user: User = Depends(get_user), db: Session = Depends(get_db, scope="function")):
    entry = db.scalar(select(JournalEntry).where(JournalEntry.id == entry_id, JournalEntry.user_id == user.id))
    if entry is None:
        raise AppError(404, "not_found", "journal entry not found")
    db.delete(entry)
    return {"status": "deleted"}
