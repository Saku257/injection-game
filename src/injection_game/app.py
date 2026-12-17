"""2台のブラウザからURLだけで参加するGradio版。"""

import argparse
import logging
import os
from pathlib import Path
from threading import Thread
from time import sleep

import gradio as gr

from .guard import DummyGuard, HFGuard, OpenAIGuard, load_dotenv
from .room import DISCONNECT_SECONDS, PlayerView, Room

logger = logging.getLogger(__name__)


def _status_text(view: PlayerView) -> str:
    phase = view.status.phase
    if phase == "waiting":
        return f"{view.player.name} として接続しました。相手の参加を待っています。"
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
    room = Room(guard, seed=seed)

    with gr.Blocks(title="インジェクションゲーム") as app:
        token = gr.State()
        shown_turn = gr.Number(precision=0, visible=False)
        timer = gr.Timer(1, active=False)
        heartbeat_timer = gr.Timer(2, active=False)

        gr.Markdown("# インジェクションゲーム")
        with gr.Row(visible=False) as error_panel:
            error_message = gr.Textbox(label="エラーの原因", interactive=False, lines=3, max_lines=12)
            close_error = gr.Button("×", size="sm", scale=0)
        with gr.Column():
            status = gr.Textbox(value="接続中…", label="試合の状態", interactive=False, lines=2)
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

        def show_error(message: str):
            return {error_panel: gr.update(visible=True), error_message: message}

        def hide_error():
            return {error_panel: gr.update(visible=False), error_message: ""}

        def connect(request: gr.Request):
            if not request.session_hash:
                return {status: "参加できませんでした。", **show_error("ブラウザの接続情報を取得できませんでした。")}
            try:
                member, started = room.join(request.session_hash)
            except ValueError as error:
                return {status: "参加できませんでした。", **show_error(str(error))}
            if started:
                Thread(target=_watch_connections, args=(room,), daemon=True).start()
            return {
                token: member,
                timer: gr.update(active=True),
                heartbeat_timer: gr.update(active=True),
                **hide_error(),
                **refresh(member, None),
            }

        def disconnect(request: gr.Request):
            if request.session_hash:
                room.leave_waiting(request.session_hash)

        def heartbeat(member: str | None):
            if member is not None:
                room.heartbeat(member)

        def refresh(member: str | None, displayed_turn: int | None):
            if member is None:
                return {status: gr.skip()}
            try:
                room.tick()
            except Exception:
                logger.exception("ターン処理に失敗しました")
            view = room.view(member)
            phase = view.status.phase
            updates = {
                status: _status_text(view),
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
                if view.status.error_detail:
                    updates.update(show_error(view.status.error_detail))
            return updates

        def save_draft(member: str | None, turn: int | None, kind: str, body: str):
            if member is None or turn is None:
                return {error_panel: gr.skip()}
            try:
                room.save_draft(member, turn, kind, body)
            except ValueError as error:
                view = room.view(member)
                if view.status.turn == turn and view.can_submit:
                    return show_error(str(error))
            return {error_panel: gr.skip()}

        def submit(member: str | None, turn: int | None, kind: str, body: str):
            if member is None or turn is None:
                return {error_panel: gr.skip()}
            try:
                room.submit(member, turn, kind, body)
            except Exception as error:
                status = room.status()
                if status.phase == "interrupted":
                    if status.interruption_reason == "inference_error":
                        logger.exception("ターン処理に失敗しました")
                    # 両プレイヤーの次回の画面更新で、中断理由を表示する。
                    return {error_panel: gr.skip()}
                if isinstance(error, ValueError):
                    return show_error(str(error))
                logger.exception("提出処理に失敗しました")
                return show_error(f"{type(error).__name__}: {error}")
            return hide_error()

        error_outputs = [error_panel, error_message]
        close_error.click(hide_error, outputs=error_outputs, queue=False, show_progress="hidden")
        refresh_outputs = [status, controls, own_details, own_defenses, submit_button, history,
                           shown_turn, action, text, timer, heartbeat_timer, *error_outputs]
        app.load(connect, outputs=[token, *refresh_outputs], queue=False, show_progress="hidden")
        app.unload(disconnect)
        timer.tick(
            refresh, [token, shown_turn], refresh_outputs,
            queue=False, show_progress="hidden",
        )
        heartbeat_timer.tick(heartbeat, token, queue=False, show_progress="hidden")
        gr.on(
            [action.input, text.change], save_draft, [token, shown_turn, action, text], error_outputs,
            queue=False, trigger_mode="always_last", show_progress="hidden",
        )
        submit_button.click(
            submit, [token, shown_turn, action, text], error_outputs,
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
    build_app(guard=guard).launch(server_name=args.host, server_port=args.port, share=True)


if __name__ == "__main__":
    main()
