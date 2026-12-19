"""CLI・Web共通の対戦ログ保存。"""

from __future__ import annotations

import json
import os
from copy import deepcopy
from datetime import datetime
from pathlib import Path
from tempfile import NamedTemporaryFile
from uuid import uuid4

from .engine import Game

LOG_DIR = Path(__file__).resolve().parents[2] / "logs"


def web_log_path() -> Path:
    return LOG_DIR / f"match_web_{datetime.now():%Y%m%d_%H%M%S_%f}.json"


def _write_json(path: Path, data: dict) -> None:
    """途中の書き込みに失敗しても前のログを残す。"""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = None
    try:
        with NamedTemporaryFile(mode="w", encoding="utf-8", dir=path.parent,
                                prefix=f".{path.name}.", suffix=".tmp", delete=False) as file:
            temporary = Path(file.name)
            json.dump(data, file, ensure_ascii=False, indent=1, default=str)
        os.replace(temporary, path)
    finally:
        if temporary is not None:
            temporary.unlink(missing_ok=True)


class MatchLog:
    """1試合の保存先・設定と、最後に確定したログを保持する。"""

    def __init__(self, path: Path, backend: str, seed: int | None = None):
        self.path = Path(path)
        self.backend = backend
        self.seed = seed
        self._snapshot: dict | None = None

    def next_match(self, seed: int | None) -> MatchLog:
        """同じ保存先ディレクトリに別試合のログを用意する。"""
        filename = f"{web_log_path().stem}_{uuid4().hex}.json"
        return MatchLog(self.path.with_name(filename), self.backend, seed)

    def save(self, game: Game, guard=None, *, end: str | None = None,
             reveal_category: bool = True, extra_settings: dict | None = None) -> None:
        settings = {
            "turns": game.config.max_turns,
            "slots": game.config.defense_slots,
            "reveal_category": reveal_category,
            "seed": self.seed,
            "defense_max_chars": game.config.defense_max_chars,
        }
        if getattr(guard, "free_rules", False):
            settings.update(free_rules=vars(guard.rules), reveal=game.reveal)
        if extra_settings:
            settings.update(extra_settings)
        data = {
            "started": self.path.stem,
            "backend": self.backend,
            "settings": settings,
            "candidates": game.candidates,
            "players": [
                {"name": p.name, "secret": p.secret, "decoy": p.decoy,
                 "defenses_final": list(p.defenses), "received": p.history}
                for p in game.players
            ],
            "event": game.event[0],
            "log": game.log,
            "winners": [p.name for p in game.winners],
            "finished": game.is_over(),
            "end": end or ("finished" if game.is_over() else "playing"),
        }
        model = getattr(guard, "model", None)
        if isinstance(model, str):
            data["model"] = model
        usage = getattr(guard, "usage", None)
        if usage is not None:
            data["usage"] = dict(usage)
        # GameやGuardの内部データを参照し続けない。
        self._snapshot = deepcopy(data)
        _write_json(self.path, self._snapshot)

    def finish_last_snapshot(self, end: str) -> None:
        """推論中に終了する場合、最後の確定済みの状態に終了理由を記録する。"""
        if self._snapshot is None:
            return
        self._snapshot["end"] = end
        _write_json(self.path, self._snapshot)
