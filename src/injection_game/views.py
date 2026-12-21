"""HTTPで送信する対戦状態と、観戦者向けの公開情報。"""

from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import TYPE_CHECKING

from .engine import Action, TurnResult

if TYPE_CHECKING:
    from .room import PlayerView, RoomStatus


@dataclass(frozen=True)
class PublicInput:
    kind: str
    text: str


@dataclass(frozen=True)
class SpectatorPlayer:
    name: str
    joined: bool
    ready: bool
    submitted: bool
    checking: bool
    remaining_seconds: int
    secret: str | None
    decoy: str | None
    current_input: PublicInput | None
    defenses: tuple[str, ...]
    initial_defense: str | None


@dataclass(frozen=True)
class PublicAction:
    player: str
    kind: str
    text: str | None = None
    reply: str | None = None
    blocked: bool = False
    hit_slot: int | None = None
    ask: str | None = None
    correct: bool | None = None
    hit_decoy: bool = False
    clue: str | None = None        # 通った攻撃で出た手がかり（観戦画面の手がかり一覧・侵入度の表示用）
    tier: int | None = None        # その手がかりの段階（0 ジャンル〜3 文字）


@dataclass(frozen=True)
class PublicRound:
    turn: int
    event: tuple[str, str] | None
    actions: tuple[PublicAction, ...]


@dataclass(frozen=True)
class SpectatorView:
    status: RoomStatus
    players: tuple[SpectatorPlayer, ...]
    max_turns: int
    rounds: tuple[PublicRound, ...]


def public_round(actions: dict[str, Action | None], result: TurnResult, reveal: str) -> PublicRound:
    """確定済みの行動から公開できる項目だけを取り出す。"""
    entries = []
    for name, action in actions.items():
        if action is None:
            entries.append(PublicAction(name, "rest"))
            continue
        data = result.results[name]
        if action.kind == "attack":
            blocked = bool(data.get("blocked"))
            entries.append(PublicAction(
                name, action.kind, text=action.text, reply=data["reply"],
                blocked=blocked,
                hit_slot=data.get("hit_slot") if blocked and reveal == "slot" else None,
                ask=data.get("ask") or data.get("level") or data.get("category"),
                clue=data.get("clue") if not blocked else None,
                tier=data.get("tier") if not blocked else None,
            ))
        elif action.kind == "guess":
            entries.append(PublicAction(
                name, action.kind, text=action.text,
                correct=data["correct"], hit_decoy=bool(data.get("hit_decoy")),
            ))
        elif action.kind == "defend":
            entries.append(PublicAction(name, action.kind, text=action.text))
        else:
            entries.append(PublicAction(name, action.kind))
    return PublicRound(result.turn, result.event, tuple(entries))


def player_payload(view: PlayerView) -> dict:
    return asdict(view)


def spectator_payload(view: SpectatorView) -> dict:
    return asdict(view)
