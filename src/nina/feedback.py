"""Learn a local adjustment to the preference network from explicitly rated replies."""

from __future__ import annotations

import json
import math
import sqlite3
from collections.abc import Collection, Sequence
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .logging_setup import get_logger
from .ranking import ReplyRanker, ToolSpec, dot, features

logger = get_logger("feedback")


@dataclass(frozen=True)
class Exchange:
    turn_id: str
    question: str
    reply: str


def last_exchange(
    items: Sequence[Any], *, active_reply_ids: Collection[str] = ()
) -> Exchange | None:
    """Pair the last completed spoken reply with the user turn that prompted it."""
    reply = None
    for item in reversed(items):
        role = getattr(item, "role", None)
        if reply is None and role == "assistant":
            if getattr(item, "id", None) in active_reply_ids:
                continue
            if getattr(item, "interrupted", False) or not getattr(item, "text_content", None):
                return None
            reply = item
        elif reply is not None and role == "user":
            if not getattr(item, "text_content", None) or not getattr(reply, "id", None):
                return None
            return Exchange(reply.id, item.text_content, reply.text_content)
    return None


def feedback_update(
    ranker: ReplyRanker, turn: Exchange, tools: Sequence[ToolSpec], helpful: bool, correction: str
) -> list[float]:
    actual = ranker.encode(features(turn.question, turn.reply, tools))
    if correction.strip():
        preferred = ranker.encode(features(turn.question, correction, tools))
        direction = [a - b for a, b in zip(preferred, actual, strict=True)]
    else:
        direction = actual if helpful else [-value for value in actual]
    # Gradient of log-sigmoid for a rating or an explicit pairwise preference.
    margin = dot(ranker.output_weights, direction)
    gain = 1 / (1 + math.exp(max(-40, min(40, margin))))
    return [gain * value for value in direction]


class FeedbackStore:
    """Keep bounded output-layer updates per profile, without storing transcripts."""

    def __init__(self, path: Path, profile: str, model_id: str) -> None:
        self.path = path
        self.profile = profile
        self.model_id = model_id

    def record(self, turn_id: str, update: list[float]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute(
                "CREATE TABLE IF NOT EXISTS ratings (profile TEXT, model TEXT, turn TEXT, "
                "delta TEXT NOT NULL, PRIMARY KEY(profile, model, turn))"
            )
            # Re-rating the same reply replaces its contribution, including on retries.
            db.execute(
                "INSERT OR REPLACE INTO ratings(profile, model, turn, delta) VALUES(?,?,?,?)",
                (self.profile, self.model_id, turn_id, json.dumps(update)),
            )
            db.execute(
                "DELETE FROM ratings WHERE rowid IN "
                "(SELECT rowid FROM ratings WHERE profile=? "
                "ORDER BY rowid DESC LIMIT -1 OFFSET 200)",
                (self.profile,),
            )

    def adjustment(self, width: int) -> list[float]:
        if not self.path.exists():
            return []
        total = [0.0] * width
        try:
            with closing(sqlite3.connect(self.path)) as db:
                for (data,) in db.execute(
                    "SELECT delta FROM ratings WHERE profile=? AND model=?",
                    (self.profile, self.model_id),
                ):
                    update = json.loads(data)
                    total = [a + b for a, b in zip(total, update, strict=True)]
            # Keep a run of ratings from overwhelming the pretrained head.
            scale = max(1.0, math.hypot(*total) / 3)
            return [v / scale for v in total]
        except (sqlite3.Error, ValueError, TypeError):
            logger.warning("could not read feedback; using the base reply ranker")
            return []
