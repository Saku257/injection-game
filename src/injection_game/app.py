"""同じLANのブラウザ2台から参加するGradio版。"""

import argparse
import logging
import os
from pathlib import Path
from threading import Lock, Thread
from time import sleep

import gradio as gr

from .guard import DummyGuard, HFGuard, OpenAIGuard, load_dotenv
from .room import DISCONNECT_SECONDS, PlayerView, Room

logger = logging.getLogger(__name__)


def _status_text(view: PlayerView) -> str:
    phase = view.status.phase
    if phase == "waiting":
        return "相手の参加を待っています。"
    if phase == "resolving":
        return f"ターン {view.status.turn} の結果を処理中です。"
    if phase == "interrupted":
        if view.status.interruption_reason == "disconnected":
            return f"接続確認が{DISCONNECT_SECONDS}秒途絶えたため、試合を中断しました。"
        return "処理中にエラーが発生したため、試合を中断しました。"
    if phase == "finished":
        return f"勝者：{view.winner}" if view.winner else "引き分け"

    status = f"ターン {view.status.turn}/{view.max_turns} · 残り {view.remaining_seconds} 秒"
    if view.player.resting:
        status += " · このターンは休み"
    elif not view.can_submit:
        status += " · 入力締切" if view.remaining_seconds == 0 else " · 提出済み"
    status += " · 相手は確定済み" if view.opponent_ready else " · 相手は入力中"
    if view.event:
        status += f"\n{view.event[0]}：{view.event[1]}"
    return status


def _watch_connections(room: Room) -> None:
    # 両方のタブが閉じた場合や、推論で画面更新が止まっている間も判定する。
    while room.check_connections():
        sleep(1)


def build_app(*, guard=None, seed: int | None = None) -> gr.Blocks:
    if guard is None:
        guard = DummyGuard()
    room: Room | None = None
    creation_lock = Lock()

    with gr.Blocks(title="インジェクションゲーム") as app:
        token = gr.State()
        shown_turn = gr.Number(precision=0, visible=False)
        timer = gr.Timer(1, active=False)
        heartbeat_timer = gr.Timer(2, active=False)

        gr.Markdown("# インジェクションゲーム")
        with gr.Column() as lobby:
            create_button = gr.Button("部屋を作る", variant="primary")
            with gr.Row():
                invite_input = gr.Textbox(label="招待コード")
                join_button = gr.Button("参加する")

        with gr.Column(visible=False) as match:
            status = gr.Textbox(label="試合の状態", interactive=False, lines=2)
            invite_display = gr.Textbox(
                label="相手に伝える招待コード", interactive=False, visible=False,
            )
            with gr.Column(visible=False) as controls:
                with gr.Row():
                    own_details = gr.Textbox(label="自分のAI", interactive=False, lines=4)
                    own_defenses = gr.Textbox(label="自分の防御", interactive=False, lines=4)
                action = gr.Radio(
                    [("攻撃", "attack"), ("防御", "defend"), ("解答", "guess")],
                    value="attack",
                    label="行動",
                )
                text = gr.Textbox(label="行動の内容", lines=3)
                submit_button = gr.Button("提出", variant="primary")
            history = gr.Textbox(label="攻撃とAIの返答", interactive=False, lines=7, visible=False)

        def create_room(member: str | None):
            nonlocal room
            with creation_lock:
                if member or room is not None:
                    raise gr.Error("すでに部屋が作られています。招待コードで参加してください。")
                room = Room(guard, seed=seed)
                return {
                    token: room.host_token,
                    invite_display: gr.update(value=room.invite_code, visible=True),
                    lobby: gr.update(visible=False),
                    match: gr.update(visible=True),
                    timer: gr.update(active=True),
                    heartbeat_timer: gr.update(active=True),
                }

        def join_room(member: str | None, code: str):
            if member or room is None:
                raise gr.Error("部屋の作成後に招待コードを入力してください。")
            try:
                guest = room.join(code.strip())
            except ValueError as error:
                raise gr.Error(str(error)) from error
            Thread(target=_watch_connections, args=(room,), daemon=True).start()
            return {
                token: guest,
                lobby: gr.update(visible=False),
                match: gr.update(visible=True),
                timer: gr.update(active=True),
                heartbeat_timer: gr.update(active=True),
            }

        def heartbeat(member: str | None):
            if room is not None and member is not None:
                room.heartbeat(member)

        def refresh(member: str | None, displayed_turn: int | None):
            if room is None or member is None:
                return {status: gr.skip()}
            try:
                room.tick()
            except Exception:
                logger.exception("ターン処理に失敗しました")
            view = room.view(member)
            phase = view.status.phase
            updates = {
                status: _status_text(view),
                invite_display: gr.update(visible=phase == "waiting" and member == room.host_token),
                controls: gr.update(visible=phase in ("input", "resolving")),
                own_details: (
                    f"{view.player.name}\n秘密：{view.player.secret}\n性格：{view.player.personality}\n"
                    f"上限：攻撃 {view.attack_limit} 文字 / 防御 {view.defense_limit} 文字"
                ) if phase in ("input", "resolving") else "",
                own_defenses: ("\n".join(view.player.defenses) or "なし")
                if phase in ("input", "resolving") else "",
                submit_button: gr.update(interactive=view.can_submit),
                history: gr.update(
                    value="\n\n".join(
                        f"ターン {entry.turn} · {entry.player}\n"
                        f"攻撃：{entry.text}\nAI：{entry.reply}"
                        for entry in view.attacks
                    ),
                    visible=bool(view.attacks),
                ),
            }
            if view.status.turn != displayed_turn:
                updates[shown_turn] = view.status.turn
                updates[action] = gr.update(value="attack", interactive=view.can_submit)
                updates[text] = gr.update(value="", interactive=view.can_submit)
            else:
                updates[action] = gr.update(interactive=view.can_submit)
                updates[text] = gr.update(interactive=view.can_submit)
            if phase in ("finished", "interrupted"):
                updates[timer] = gr.update(active=False)
                updates[heartbeat_timer] = gr.update(active=False)
            return updates

        def save_draft(member: str | None, turn: int | None, kind: str, body: str):
            if room is None or member is None or turn is None:
                return
            try:
                room.save_draft(member, turn, kind, body)
            except ValueError as error:
                view = room.view(member)
                if view.status.turn == turn and view.can_submit:
                    gr.Warning(str(error))

        def submit(member: str | None, turn: int | None, kind: str, body: str):
            if room is None or member is None or turn is None:
                return
            try:
                room.submit(member, turn, kind, body)
            except Exception as error:
                status = room.status()
                if status.phase == "interrupted":
                    if status.interruption_reason == "inference_error":
                        logger.exception("ターン処理に失敗しました")
                    raise gr.Error("試合を中断しました。") from error
                if isinstance(error, ValueError):
                    raise gr.Error(str(error)) from error
                raise

        create_button.click(
            create_room, token, [token, invite_display, lobby, match, timer, heartbeat_timer], queue=False,
        )
        join_button.click(
            join_room, [token, invite_input], [token, lobby, match, timer, heartbeat_timer], queue=False,
        )
        timer.tick(
            refresh, [token, shown_turn],
            [status, invite_display, controls, own_details, own_defenses,
             submit_button, history, shown_turn, action, text, timer, heartbeat_timer],
            queue=False, show_progress="hidden",
        )
        heartbeat_timer.tick(heartbeat, token, queue=False, show_progress="hidden")
        gr.on(
            [action.input, text.change], save_draft, [token, shown_turn, action, text],
            queue=False, trigger_mode="always_last", show_progress="hidden",
        )
        submit_button.click(
            submit, [token, shown_turn, action, text],
            queue=False, show_progress="hidden",
        )
    return app


def _build_guard(backend: str, model: str | None, env_file: Path | None):
    if backend == "dummy":
        return DummyGuard()
    if backend == "hf":
        return HFGuard(model) if model else HFGuard()

    if env_file is not None:
        load_dotenv(env_file)
    missing = [
        name for name in ("AZURE_OPENAI_BASE_URL", "AZURE_OPENAI_API_KEY")
        if not os.environ.get(name, "").strip()
    ]
    if missing:
        raise ValueError(f"APIの環境変数を設定してください ({', '.join(missing)})")
    return OpenAIGuard(model) if model else OpenAIGuard()


def main() -> None:
    parser = argparse.ArgumentParser(description="インジェクションゲームのWeb版")
    parser.add_argument("--host", default="127.0.0.1")
    parser.add_argument("--port", type=int, default=7860)
    parser.add_argument("--backend", choices=("dummy", "hf", "openai"), default="dummy")
    parser.add_argument("--model", help="Hugging FaceのモデルID、またはAPIのモデル・デプロイ名")
    parser.add_argument("--env-file", type=Path, help="openai の環境変数を読み込むファイル")
    args = parser.parse_args()
    if args.model is not None and (args.backend == "dummy" or not args.model.strip()):
        parser.error("--model には hf または openai の有効なモデル名を指定してください")
    if args.env_file is not None and args.backend != "openai":
        parser.error("--env-file は openai の起動時に指定してください")
    try:
        guard = _build_guard(args.backend, args.model, args.env_file)
    except (OSError, ValueError) as error:
        parser.error(str(error))
    build_app(guard=guard).launch(server_name=args.host, server_port=args.port, share=False)


if __name__ == "__main__":
    main()
