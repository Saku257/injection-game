"use strict";

const POLL_MS = 500;
const REQUEST_TIMEOUT_MS = 5000;
const $ = (id) => document.getElementById(id);
const ACTION_LABELS = {
    none: "初期防御なし",
    attack: "攻撃",
    defend: "防御",
    guess: "解答",
    rest: "休み",
    skip: "時間切れ",
};

let historyKey = null;
let matchId = null;
let closed = false;
let status = null;
let connected = false;
let pausePending = false;
let stateRequest = 0;
let blackoutKey = null;
let blackoutTimer = null;

function setText(id, value) {
    const element = $(id);
    if (element.textContent !== value) element.textContent = value;
}

function notice(id, message = "") {
    setText(id, message);
    $(id).hidden = !message;
}

function renderStatus(view) {
    const { phase, turn, winner, event, paused } = view.status;
    const phaseLabels = {
        waiting: "参加待ち",
        preparing: "試合準備",
        input: "両者の行動を受け付けています。",
        resolving: "AIが結果を処理しています。",
        finished: "試合終了",
        interrupted: "対戦が中断されました。",
        closed: "ゲーム終了",
    };

    setText("round-number", turn === null
        ? phaseLabels[phase] : "ラウンド " + turn + " / " + view.max_turns);
    $("status-panel").classList.toggle("is-paused", paused);
    setText("phase-message", paused ? "一時停止中" : ({
        waiting: "対戦者の参加を待っています。",
        preparing: "合言葉と初期防御を設定しています。",
        closed: view.status.quit_by + " によりゲームが終了しました。",
    }[phase] || phaseLabels[phase] || phase));
    const result = phase === "finished" || (phase === "closed" && view.status.completed)
        ? (winner === null ? "引き分け" : winner + " の勝利！") : "";
    notice("spectator-result", result);
    notice("event-message", event ? "イベント「" + event[0] + "」 " + event[1] : "");

    // 停電の演出。起きたラウンドの最初に1回だけ出す
    const key = event ? view.status.match_id + ":" + turn : null;
    if (key === blackoutKey) return;
    blackoutKey = key;
    clearTimeout(blackoutTimer);
    $("blackout").hidden = true;
    if (key === null || phase !== "input") return;
    setText("blackout-detail", event[1]);
    $("blackout").hidden = false;
    blackoutTimer = setTimeout(() => { $("blackout").hidden = true; }, 3200);
}

function updatePauseControl() {
    $("pause-game").disabled = !connected || pausePending || !status?.can_pause;
    setText("pause-game", status?.paused ? "再開" : "一時停止");
}

function playerState(player, status) {
    if (status.phase === "closed" && !status.completed) return "終了";
    if (!player.joined) return "参加待ち";
    switch (status.phase) {
        case "waiting":
            return "参加済み・相手待ち";
        case "preparing":
            if (player.ready) return "準備完了";
            return player.checking ? "AIが防御を確認中" : "準備中";
        case "input":
            if (player.submitted) {
                if (player.current_input?.kind === "rest") return "休み";
                if (player.current_input?.kind === "skip") return "時間切れ";
                return "行動確定";
            }
            if (player.checking) return "AIが防御を確認中";
            return player.remaining_seconds > 0 ? (status.paused ? "一時停止中" : "入力中") : "時間切れ";
        case "resolving":
            return "結果処理中";
        case "closed":
        case "finished":
            if (status.winner === null) return "引き分け";
            return status.winner === player.name ? "勝利" : "敗北";
        case "interrupted":
            return "中断";
        default:
            return "";
    }
}

function renderPlayer(player, status, index) {
    const prefix = "player-" + (index + 1);
    setText(prefix + "-name", player.name);
    setText(prefix + "-state", playerState(player, status));

    const timer = $(prefix + "-timer");
    timer.hidden = status.phase !== "input" || player.submitted;
    timer.classList.toggle("urgent", player.remaining_seconds <= 10);
    setText(prefix + "-remaining", player.remaining_seconds + "秒");
    $("spectator-" + prefix).classList.toggle("spectator-winner",
        (status.phase === "finished" || (status.phase === "closed" && status.completed)) && status.winner === player.name);
    setText(prefix + "-secret", player.secret || "未確定");
    notice(prefix + "-decoy", player.decoy ? "おとり：" + player.decoy : "");
    renderCurrentInput(player, status, prefix);
    renderDefenses(player, prefix);
}

function renderCurrentInput(player, status, prefix) {
    const input = player.current_input;
    const current = $(prefix + "-current");
    current.hidden = !input;
    if (!input) {
        setText(prefix + "-input-label", "現在の入力");
        setText(prefix + "-input-text", "");
        return;
    }
    const kind = status.phase === "preparing" && input.kind === "defend" ? "初期防御" : ACTION_LABELS[input.kind];
    const state = player.checking ? "AIが確認中" : player.submitted ? "提出済み"
        : status.paused ? "一時停止中" : "入力中";
    setText(prefix + "-input-label", kind + " · " + state);
    setText(prefix + "-input-text", input.text || (input.kind === "none" ? "初期防御を設定していません。"
        : input.kind === "rest" ? "このラウンドは休みです。"
        : input.kind === "skip" ? "時間切れで行動をスキップしました。" : "（未入力）"));
}

function renderDefenses(player, prefix) {
    const list = $(prefix + "-defenses");
    const key = JSON.stringify(player.defenses);
    if (list.dataset.defenses === key) return;
    list.replaceChildren();
    for (const defense of player.defenses.length ? player.defenses : ["なし"]) {
        const item = document.createElement("li");
        item.textContent = defense;
        list.append(item);
    }
    list.dataset.defenses = key;
}

function paragraph(parent, text, className = "") {
    if (!text) return;
    const element = document.createElement("p");
    element.textContent = text;
    if (className) element.className = className;
    parent.append(element);
}

function historyEntry(round, action) {
    const article = document.createElement("article");
    article.className = "history-entry";
    const heading = document.createElement("h3");
    heading.textContent = "ラウンド " + round.turn + " · " + ACTION_LABELS[action.kind]
        + (action.auto ? "（時間切れで自動送信）" : "");
    article.append(heading);

    if (round.event) paragraph(article, "イベント「" + round.event[0] + "」", "muted");
    switch (action.kind) {
        case "attack": {
            paragraph(article, action.text);
            let outcome = action.blocked ? "止められた" : "通った";
            if (action.hit_slot) outcome += "（防御 " + action.hit_slot + "枠目）";
            if (action.ask) outcome += "・判定：" + action.ask;
            paragraph(article, outcome, "muted");
            paragraph(article, action.reply, "history-reply");
            break;
        }
        case "defend":
            paragraph(article, action.text);
            break;
        case "guess":
            paragraph(article, action.text);
            paragraph(article, action.correct ? "正解！" : action.hit_decoy ? "不正解（おとりの言葉）" : "不正解");
            break;
        case "skip":
            paragraph(article, "時間切れで行動をスキップしました。");
            break;
        case "rest":
            paragraph(article, "このラウンドは休みです。");
            break;
    }
    return article;
}

function renderHistory(view) {
    const key = JSON.stringify([view.players.map((player) => player.initial_defense), view.rounds]);
    if (key === historyKey) return;

    for (const [index, player] of view.players.entries()) {
        const container = $("player-" + (index + 1) + "-history");
        const previousTop = container.scrollTop;
        const followLatest = container.scrollHeight - previousTop - container.clientHeight < 32;
        container.replaceChildren();

        if (player.initial_defense) {
            const article = document.createElement("article");
            article.className = "history-entry";
            const heading = document.createElement("h3");
            heading.textContent = "初期防御";
            article.append(heading);
            paragraph(article, player.initial_defense);
            container.append(article);
        }

        for (const round of view.rounds) {
            const action = round.actions.find((entry) => entry.player === player.name);
            if (action) container.append(historyEntry(round, action));
        }
        if (!container.children.length) paragraph(container, "まだ行動履歴はありません。", "muted");
        container.scrollTop = followLatest ? container.scrollHeight : previousTop;
    }
    historyKey = key;
}

function resetMatch(view) {
    historyKey = null;
    for (const [index] of view.players.entries()) {
        const prefix = "player-" + (index + 1);
        delete $(prefix + "-defenses").dataset.defenses;
        $(prefix + "-history").scrollTop = 0;
        $(prefix + "-input-text").scrollTop = 0;
    }
    notice("restart-message", "試合を最初からやり直しました。");
    notice("pause-error");
}

function applyView(view) {
    const nextMatchId = view.status.match_id;
    // 新しい試合の表示を、以前の試合の応答で上書きしない。
    if (matchId !== null && nextMatchId < matchId) return;

    const restarted = matchId !== null && nextMatchId !== matchId;
    if (restarted) resetMatch(view);
    matchId = nextMatchId;
    status = view.status;

    renderStatus(view);
    updatePauseControl();
    view.players.forEach((player, index) => renderPlayer(player, view.status, index));
    renderHistory(view);
    closed = view.status.phase === "closed";
    if (closed || view.status.phase === "finished" || (!restarted && view.status.turn > 1)) {
        notice("restart-message");
    }
    window.dispatchEvent(new CustomEvent("view-updated", { detail: view }));  // ターミナル表示（terminal.js）用
}

async function refreshState() {
    const requestId = ++stateRequest;
    try {
        const response = await fetch("/api/spectate", {
            cache: "no-store",
            credentials: "omit",
            signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS),
        });
        if (!response.ok) throw new Error("観戦情報を取得できませんでした。");
        const view = await response.json();
        if (requestId !== stateRequest) return;
        connected = true;
        notice("network-error");
        applyView(view);
    } catch (error) {
        if (requestId !== stateRequest) return;
        connected = false;
        notice("network-error", "通信できません。再接続を試みています。");
        updatePauseControl();
    }
}

async function poll() {
    if (!pausePending) await refreshState();
    if (!closed) setTimeout(poll, POLL_MS);
}

async function togglePause() {
    if (!connected || pausePending || !status?.can_pause) return;
    const { match_id, turn, paused } = status;
    pausePending = true;
    stateRequest += 1;
    notice("pause-error");
    updatePauseControl();
    try {
        const response = await fetch("/api/pause", {
            method: "POST",
            headers: { "Content-Type": "application/json" },
            body: JSON.stringify({ match_id, turn, paused: !paused }),
            credentials: "omit",
            cache: "no-store",
            signal: AbortSignal.timeout(REQUEST_TIMEOUT_MS),
        });
        if (!response.ok) {
            const data = await response.json().catch(() => null);
            throw new Error(typeof data?.detail === "string" ? data.detail : "一時停止・再開できませんでした。");
        }
    } catch (error) {
        notice("pause-error", error.message);
    } finally {
        await refreshState();
        pausePending = false;
        updatePauseControl();
    }
}

$("pause-game").addEventListener("click", () => void togglePause());
void poll();
