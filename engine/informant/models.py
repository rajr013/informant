"""The journal data model.

One database holds every record Telegram, the web app and Claude read.
Three rules shape it:

1. Append-only. Nothing is updated in place. A correction is a new row that
   names the row it supersedes.
2. Every row carries a UTC timestamp.
3. Rows link to their neighbours: card -> prompts -> replies -> fills -> outcome,
   with headlines and events attached to whatever they were shown beside.

The models run on Postgres in production and on SQLite in tests.
"""

from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import JSON, DateTime, Float, ForeignKey, Integer, String, Text, TypeDecorator
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship


def utcnow() -> datetime:
    return datetime.now(timezone.utc)


class UTCDateTime(TypeDecorator):
    """Stores UTC and always hands back a time-zone-aware value, on any database."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value, dialect):
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("timestamps must carry a time zone")
        return value.astimezone(timezone.utc)

    def process_result_value(self, value, dialect):
        if value is None:
            return None
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value.astimezone(timezone.utc)


class Base(DeclarativeBase):
    pass


class Card(Base):
    """A proposal: the plan, both sides costed, a verdict and a grade."""

    __tablename__ = "card"
    id: Mapped[int] = mapped_column(primary_key=True)
    created_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    expires_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    underlying: Mapped[str] = mapped_column(String(40))
    symbol: Mapped[str] = mapped_column(String(20))
    category: Mapped[str] = mapped_column(String(20))
    setup: Mapped[str] = mapped_column(String(40))
    grade: Mapped[str] = mapped_column(String(12))        # unproven, proven, negative
    verdict: Mapped[str] = mapped_column(String(8))       # long, short, neither
    why_now: Mapped[str] = mapped_column(Text)
    plan: Mapped[dict] = mapped_column(JSON)              # ladder in and out, stop, targets
    both_sides: Mapped[dict] = mapped_column(JSON)        # break-even move for each side
    market_state: Mapped[dict] = mapped_column(JSON, default=dict)

    prompts: Mapped[list["Prompt"]] = relationship(back_populates="card")
    positions: Mapped[list["Position"]] = relationship(back_populates="card")


class Position(Base):
    """Something you hold, whether or not it came from a card."""

    __tablename__ = "position"
    id: Mapped[int] = mapped_column(primary_key=True)
    opened_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    card_id: Mapped[int | None] = mapped_column(ForeignKey("card.id"))
    symbol: Mapped[str] = mapped_column(String(20))
    book: Mapped[str] = mapped_column(String(8), default="real")   # real or shadow
    thesis: Mapped[str | None] = mapped_column(Text)

    card: Mapped[Card | None] = relationship(back_populates="positions")
    fills: Mapped[list["Fill"]] = relationship(back_populates="position")
    prompts: Mapped[list["Prompt"]] = relationship(back_populates="position")


class Prompt(Base):
    """A co-pilot prompt, shock alert or carry check: what fired, when and why."""

    __tablename__ = "prompt"
    id: Mapped[int] = mapped_column(primary_key=True)
    fired_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    kind: Mapped[str] = mapped_column(String(20))   # uplift_stop, trim, stay_in, pull_out, shock, carry_check
    card_id: Mapped[int | None] = mapped_column(ForeignKey("card.id"))
    position_id: Mapped[int | None] = mapped_column(ForeignKey("position.id"))
    reason: Mapped[dict] = mapped_column(JSON)
    proposal: Mapped[dict] = mapped_column(JSON, default=dict)

    card: Mapped[Card | None] = relationship(back_populates="prompts")
    position: Mapped[Position | None] = relationship(back_populates="prompts")
    replies: Mapped[list["Reply"]] = relationship(back_populates="prompt")


class Reply(Base):
    """What you did with a card or prompt, or anything you typed."""

    __tablename__ = "reply"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    channel: Mapped[str] = mapped_column(String(10))    # telegram or web
    action: Mapped[str] = mapped_column(String(12))     # followed, overruled, ignored, text
    text: Mapped[str | None] = mapped_column(Text)
    reason: Mapped[str | None] = mapped_column(String(40))
    prompt_id: Mapped[int | None] = mapped_column(ForeignKey("prompt.id"))
    card_id: Mapped[int | None] = mapped_column(ForeignKey("card.id"))
    supersedes_id: Mapped[int | None] = mapped_column(ForeignKey("reply.id"))

    prompt: Mapped[Prompt | None] = relationship(back_populates="replies")


class Fill(Base):
    """One buy or sell, at the price and time you gave."""

    __tablename__ = "fill"
    id: Mapped[int] = mapped_column(primary_key=True)
    at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    position_id: Mapped[int] = mapped_column(ForeignKey("position.id"))
    side: Mapped[str] = mapped_column(String(4))        # buy or sell
    price: Mapped[float] = mapped_column(Float)
    shares: Mapped[float] = mapped_column(Float)
    source: Mapped[str] = mapped_column(String(12))     # text, screenshot or shadow
    raw: Mapped[str | None] = mapped_column(Text)
    supersedes_id: Mapped[int | None] = mapped_column(ForeignKey("fill.id"))

    position: Mapped[Position] = relationship(back_populates="fills")


class Outcome(Base):
    """The result of a closed position, in money and percent."""

    __tablename__ = "outcome"
    id: Mapped[int] = mapped_column(primary_key=True)
    closed_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    position_id: Mapped[int] = mapped_column(ForeignKey("position.id"))
    pnl_money: Mapped[float] = mapped_column(Float)
    pnl_pct: Mapped[float] = mapped_column(Float)
    currency: Mapped[str] = mapped_column(String(3))
    verdict: Mapped[str | None] = mapped_column(String(24))   # one of the six review verdicts
    carry_choices: Mapped[dict] = mapped_column(JSON, default=dict)


class Headline(Base):
    """A headline with its source and link. The article text is never stored."""

    __tablename__ = "headline"
    id: Mapped[int] = mapped_column(primary_key=True)
    published_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    received_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    source: Mapped[str] = mapped_column(String(80))
    title: Mapped[str] = mapped_column(Text)
    url: Mapped[str] = mapped_column(Text)
    event_tag: Mapped[str] = mapped_column(String(24), default="unscheduled")
    underlyings: Mapped[list] = mapped_column(JSON, default=list)
    summary: Mapped[str | None] = mapped_column(Text)

    shown: Mapped[list["HeadlineShown"]] = relationship(back_populates="headline")


class HeadlineShown(Base):
    """Where a headline was put in front of you: beside a card, a prompt or a chat answer."""

    __tablename__ = "headline_shown"
    id: Mapped[int] = mapped_column(primary_key=True)
    shown_at: Mapped[datetime] = mapped_column(UTCDateTime, default=utcnow)
    headline_id: Mapped[int] = mapped_column(ForeignKey("headline.id"))
    card_id: Mapped[int | None] = mapped_column(ForeignKey("card.id"))
    prompt_id: Mapped[int | None] = mapped_column(ForeignKey("prompt.id"))
    reply_id: Mapped[int | None] = mapped_column(ForeignKey("reply.id"))

    headline: Mapped[Headline] = relationship(back_populates="shown")


class Event(Base):
    """A scheduled release and how the market moved after it."""

    __tablename__ = "event"
    id: Mapped[int] = mapped_column(primary_key=True)
    tag: Mapped[str] = mapped_column(String(24))        # eia, fomc, opec, cpi, earnings ...
    name: Mapped[str] = mapped_column(String(120))
    underlying: Mapped[str | None] = mapped_column(String(40))
    scheduled_at: Mapped[datetime] = mapped_column(UTCDateTime)
    released_at: Mapped[datetime | None] = mapped_column(UTCDateTime)
    move_1h: Mapped[float | None] = mapped_column(Float)
    move_4h: Mapped[float | None] = mapped_column(Float)
    move_24h: Mapped[float | None] = mapped_column(Float)


def create_all(engine) -> None:
    Base.metadata.create_all(engine)
