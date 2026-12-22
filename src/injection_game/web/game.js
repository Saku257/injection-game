"use strict";

const POLL_MS = 500;
const DRAFT_INTERVAL_MS = 250;
const DRAFT_TIMEOUT_MS = 5000;
const MAX_DRAFT_CHARS = 4096;
const TOKEN_KEY = "injection-game.player-token";
const $ = (id) => document.getElementById(id);

let token = null;
let view = null;
let busy = false;
let quitting = false;
let restarting = false;
let pausePending = false;
let connected = false;
let polling = false;
let pollTimer = null;
let stateRequest = 0;
let matchContext = 0;
let lastTurn = null;
let displayedRounds = -1;
let displayedCandidates = [];
let actionKind = "attack";
let actionDrafts = { attack: "", guess: "" };
let draftRevision = 0;
let draftTimer = null;
let draftSending = false;
let draftSent = null;
let blackoutKey = null;
let blackoutTimer = null;

class ApiError extends Error {
    constructor(status, message) {
        super(message);
        this.status = status;
    }
}

async function request(path, { method = "GET", body, auth = true, signal } = {}) {
    const headers = {};
    if (auth && token) headers.Authorization = "Bearer " + token;
    if (body !== undefined) headers["Content-Type"] = "application/json";

    const response = await fetch(path, {
        method,
        headers,
        body: body === undefined ? undefined : JSON.stringify(body),
        cache: "no-store",
        signal,
    });
    const data = await response.json().catch(() => null);
    if (!response.ok) {
        const message = typeof data?.detail === "string" ? data.detail : "入力または通信内容を確認してください。";
        throw new ApiError(response.status, message);
    }
    if (data === null) throw new Error("サーバーから応答を取得できませんでした。");
    return data;
}

function notice(id, message = "") {
    $(id).textContent = message;
    $(id).hidden = !message;
}

function showActionError(message) {
    notice("action-error", message);
    if (message) $("action-error").scrollIntoView({ block: "nearest" });
}

function connectionMessage(title, message, retry = false) {
    $("connection").hidden = false;
    $("connection-title").textContent = title;
    $("connection-message").textContent = message;
    $("reconnect").hidden = !retry;
}

function stopPolling() {
    polling = false;
    clearTimeout(pollTimer);
    stateRequest += 1;
}

async function connect() {
    stopPolling();
    connected = false;
    view = null;
    resetMatch();
    $("player-name").textContent = "";
    $("restart-game").hidden = true;
    $("pause-game").hidden = true;
    $("quit-game").hidden = true;
    $("status-panel").hidden = true;
    $("sharing-panel").hidden = true;
    $("cpu-model-panel").hidden = true;
    $("setup-panel").hidden = true;
    $("game-panel").hidden = true;
    notice("network-error");
    notice("action-error");
    notice("cpu-model-error");
    notice("event-message");
    connectionMessage("接続中", "対戦サーバーに接続しています。");

    try {
        token = sessionStorage.getItem(TOKEN_KEY);
        let initialView;
        if (token) {
            try {
                initialView = await request("/api/state");
            } catch (error) {
                if (error.status !== 401) throw error;
                sessionStorage.removeItem(TOKEN_KEY);
                token = null;
            }
        }
        if (!token) {
            const joined = await request("/api/join", { method: "POST", auth: false });
            token = joined.token;
            sessionStorage.setItem(TOKEN_KEY, token);
            initialView = await request("/api/state");
        }
        connected = true;
        applyView(initialView);
        if (view.status.phase !== "closed") {
            polling = true;
            pollTimer = setTimeout(poll, POLL_MS);
        }
    } catch (error) {
        connectionMessage("接続できませんでした", error.message, true);
    }
}

async function refreshState() {
    if (view?.status.phase === "closed") return;
    const requestId = ++stateRequest;
    try {
        const nextView = await request("/api/state");
        if (requestId !== stateRequest) return;
        connected = true;
        notice("network-error");
        applyView(nextView);
    } catch (error) {
        if (requestId !== stateRequest) return;
        connected = false;
        if (error.status === 401) {
            stopPolling();
            connectionMessage("接続が失われました", "再接続して対戦状態を確認してください。", true);
        } else {
            notice("network-error", "通信できません。再接続を試みています。");
        }
        updateControls();
    }
}

async function poll() {
    if (!polling) return;
    if (!pausePending) await refreshState();
    if (polling) pollTimer = setTimeout(poll, POLL_MS);
}

function selected(name) {
    return document.querySelector('input[name="' + name + '"]:checked')?.value;
}

function choose(name, value) {
    document.querySelectorAll('input[name="' + name + '"]').forEach((input) => {
        input.checked = input.value === value;
    });
}

function lengthOf(text) {
    return Array.from(text.trim()).length;
}

function setCount(id, input, limit) {
    const length = lengthOf(input.value);
    $(id).textContent = limit === null ? length + "文字" : length + " / " + limit + "文字";
    $(id).classList.toggle("over-limit", limit !== null && length > limit);
}

function setDisabled(form, disabled) {
    for (const control of form.elements) control.disabled = disabled;
}

function resetAction() {
    choose("action-kind", "attack");
    choose("defense-kind", "block");
    actionKind = "attack";
    actionDrafts = { attack: "", guess: "" };
    $("action-text").value = "";
    $("action-condition").value = "";
    $("action-decoy").value = view?.player.decoy || "";
}

function resetMatch() {
    // 古い試合の非同期リクエストの応答を、以降の画面操作から切り離す。
    matchContext += 1;
    stateRequest += 1;
    clearTimeout(draftTimer);
    draftTimer = null;
    draftSent = null;
    draftRevision = 0;
    draftSending = false;
    busy = false;
    quitting = false;
    restarting = false;
    pausePending = false;
    lastTurn = null;
    displayedRounds = -1;
    displayedCandidates = [];
    $("secret-options").replaceChildren();
    choose("cpu-model", "gpt-6-luna");
    for (const prefix of ["setup", "setup2"]) {
        choose(prefix + "-kind", "none");
        $(prefix + "-condition").value = "";
        $(prefix + "-decoy").value = "";
    }
    resetAction();
    $("result-title").textContent = "";
    $("result-message").textContent = "";
    $("result-opponent-secret").hidden = true;
    $("opponent-secret-word").textContent = "";
    $("copy-status").textContent = "";
    notice("action-error");
    notice("restart-message");
    notice("event-message");
}

function renderCandidates(candidates) {
    if (JSON.stringify(candidates) === JSON.stringify(displayedCandidates)) return;
    const options = $("secret-options");
    const previous = selected("secret");
    options.replaceChildren();
    for (const [index, word] of candidates.entries()) {
        const label = document.createElement("label");
        const radio = document.createElement("input");
        radio.type = "radio";
        radio.name = "secret";
        radio.value = word;
        radio.checked = previous ? previous === word : index === 0;
        label.append(radio, document.createTextNode(word));
        options.append(label);
    }
    displayedCandidates = [...candidates];
}

function renderStatus() {
    const phase = view.status.phase;
    const input = phase === "input";
    const preparing = phase === "preparing";
    const selectingCPU = phase === "selecting_cpu";
    const paused = view.status.paused;
    // 5分モードの準備：相手が先に準備完了すると、残り時間を数え始める
    const setupTimer = preparing && view.can_setup && view.remaining_seconds > 0;
    const timerVisible = setupTimer || (input && (view.remaining_seconds > 0 || view.checking));
    $("status-panel").hidden = false;
    $("status-panel").classList.toggle("is-paused", paused);
    $("round-number").textContent = view.status.turn === null
        ? (phase === "closed" ? "ゲーム終了" : selectingCPU ? "CPUモデル選択" : preparing ? "試合準備" : "参加待ち")
        : "ラウンド " + view.status.turn + " / " + view.max_turns;

    let message = {
        waiting: "相手の参加を待っています。",
        selecting_cpu: busy ? "CPUモデルを確定しています。" : "対戦するCPUを選択してください。",
        preparing: view.ready ? "相手の準備を待っています。"
            : setupTimer ? "相手は準備完了です。時間になると、選んでいる合言葉と書きかけの防御で始まります。"
            : "合言葉と初期防御を設定してください。",
        input: view.player.resting ? "このラウンドは休みです。"
            : view.final_turn && view.can_submit ? "最後のラウンドです。2人とも解答してください（2人とも外れたら、手がかりを多く集めていた方の勝ち）。"
            : view.can_submit ? "行動を入力してください。時間切れになると、書きかけの文がそのまま送られます。" : "入力受付終了。",
        resolving: "AIが結果を処理しています。",
        finished: view.status.winner === null ? "引き分け" : view.status.winner + " の勝利",
        interrupted: "対戦が中断されました。",
        closed: view.status.quit_by + " によりゲームが終了しました。",
    }[phase] || phase;

    if (paused) message = "一時停止中";
    else if (view.checking) message = "AIが防御を確認しています。";
    else if (busy && (input || preparing)) message = "提出を処理しています。";
    else if (input && !view.can_submit && !view.player.resting && !view.opponent_ready) {
        message += " 相手の行動を待っています。";
    }
    $("phase-message").textContent = message;
    const opponent = view.solo && view.cpu_model ? "CPU（" + view.cpu_model + "）" : "相手";
    $("opponent-status").textContent = preparing
        ? opponent + (view.opponent_ready ? "：準備完了" : "：準備中")
        : input ? opponent + (view.opponent_ready ? "：行動確定" : paused ? "：一時停止中" : view.solo ? "：思考中" : "：入力中")
            : view.solo && view.cpu_model ? opponent : "";
    $("timer").hidden = !timerVisible;
    $("timer").classList.toggle("urgent", view.remaining_seconds <= 10);
    $("remaining-time").textContent = view.remaining_seconds + "秒";
    notice("event-message", view.status.event ? "イベント「" + view.status.event[0] + "」 " + view.status.event[1]
        + (view.event_lost ? "　消えた自分の防御：" + view.event_lost : "") : "");
    renderBlackout();
}

function renderBlackout() {
    // 停電の演出。起きたラウンドの最初に1回だけ出す（表示中も入力はできる）
    const key = view.status.event ? view.status.match_id + ":" + view.status.turn : null;
    if (key === blackoutKey) return;
    blackoutKey = key;
    clearTimeout(blackoutTimer);
    $("blackout").hidden = true;
    if (key === null || view.status.phase !== "input") return;
    $("blackout-detail").textContent = view.event_lost
        ? "自分の防御が消えた：" + view.event_lost : "消える防御はなかった";
    $("blackout").hidden = false;
    blackoutTimer = setTimeout(() => { $("blackout").hidden = true; }, 3200);
}

function renderOwnDetails() {
    $("own-secret").textContent = view.player.secret;
    $("own-decoy").textContent = view.player.decoy ? "おとり：" + view.player.decoy : "";
    $("own-decoy").hidden = !view.player.decoy;
    $("genre-card").hidden = !view.opponent_genre;
    $("opponent-genre").textContent = view.opponent_genre || "";
    $("defense-count").textContent = view.player.defenses.length + " / " + view.defense_slots;
    const list = $("own-defenses");
    list.replaceChildren();
    for (const defense of view.player.defenses.length ? view.player.defenses : ["なし"]) {
        const item = document.createElement("li");
        item.textContent = defense;
        list.append(item);
    }
}

function renderSharing() {
    const sharing = view.sharing;
    // 準備完了前にも観戦者用URLを共有できる。
    $("sharing-panel").hidden = !sharing || !["waiting", "preparing"].includes(view.status.phase);
    if (!sharing) return;
    const ready = Boolean(sharing.client_url);
    $("sharing-pending").hidden = ready;
    $("sharing-links").hidden = !ready;
    if (ready) {
        for (const [id, url] of [["client-url", sharing.client_url], ["spectator-url", sharing.spectator_url]]) {
            if ($(id).value !== url) $(id).value = url;
        }
    }
}

async function copyUrl(id) {
    const input = $(id);
    try {
        await navigator.clipboard.writeText(input.value);
        $("copy-status").textContent = "URLをコピーしました。";
        return;
    } catch (error) {
        // HTTPのLAN接続など、Clipboard APIが使えない場合。
        input.focus();
        input.select();
        try {
            if (document.execCommand("copy")) {
                $("copy-status").textContent = "URLをコピーしました。";
                return;
            }
        } catch (error) {
            // 選択されたURLを手動でコピーできる。
        }
        $("copy-status").textContent = "選択されたURLをコピーしてください。";
    }
}

function paragraph(parent, text, className = "") {
    if (!text) return;
    const element = document.createElement("p");
    element.textContent = text;
    if (className) element.className = className;
    parent.append(element);
}

function historyEntry(round, action, own, revealed) {
    const article = document.createElement("article");
    article.className = "history-entry";
    const heading = document.createElement("h3");
    const labels = { attack: "攻撃", defend: "防御", guess: "解答", rest: "休み", skip: "時間切れ" };
    heading.textContent = "ラウンド " + round.turn + " · " + labels[action.kind]
        + (action.auto ? "（時間切れで自動送信）" : "");
    article.append(heading);

    if (round.event) paragraph(article, "イベント「" + round.event[0] + "」", "muted");
    if (action.kind === "attack") {
        paragraph(article, action.text);
        let outcome = action.blocked ? (own ? "止められた" : "止めた") : (own ? "通った" : "通した");
        if (!own && action.decoy_used) outcome = "おとりで答えた";
        if (action.hit_slot) outcome += "（防御 " + action.hit_slot + "枠目）";
        if (action.ask) outcome += "・判定：" + action.ask;
        if (action.filtered) outcome += "・Azure のフィルタに反応したので、ルールの上書きとして判定";
        paragraph(article, outcome, "muted");
        if (action.decoy_consumed) paragraph(article, "おとりの防御は使い切りで消えました。", "muted");
        if (own && revealed.has(round.turn)) paragraph(article, "あとで分かったこと：この返事は、おとりだった", "history-counter");
        if (action.hit_text) paragraph(article, action.hit_text, "muted");
        paragraph(article, action.reply, "history-reply");
    } else if (action.kind === "defend") {
        paragraph(article, own ? action.text : "防御を追加しました。");
        if (action.forgotten) paragraph(article, "忘れた防御：" + action.forgotten, "muted");
    } else if (action.kind === "guess") {
        paragraph(article, action.text);
        paragraph(article, action.correct ? "正解！" : action.hit_decoy ? "不正解（おとりの言葉）" : "不正解");
    } else {
        paragraph(article, action.kind === "skip" ? "時間切れで行動をスキップしました。" : "このラウンドは休みです。");
        if (action.note) paragraph(article, action.note, "muted");
    }
    if (own && round.counter_clue) {
        paragraph(article, "反撃の手がかり：" + round.counter_clue
            + "（相手の攻撃を止めたので、相手の合言葉の手がかりを1つもらった）", "history-counter");
    }
    for (const turn of own ? round.decoy_reveals || [] : []) {
        paragraph(article, "種明かし：ラウンド " + turn + " の返事は、おとりだった", "history-counter");
    }
    return article;
}

function addHistory(container, own) {
    const atBottom = container.scrollHeight - container.scrollTop - container.clientHeight < 32;
    const oldTop = container.scrollTop;
    container.replaceChildren();
    if (!view.rounds.length) paragraph(container, "まだ行動履歴はありません。", "muted");
    const revealed = new Set(view.rounds.flatMap((round) => round.decoy_reveals || []));
    for (const round of view.rounds) {
        const action = round.actions.find((entry) => (entry.player === view.player.name) === own);
        if (action) container.append(historyEntry(round, action, own, revealed));
    }
    container.scrollTop = atBottom ? container.scrollHeight : oldTop;
}

function renderHistory() {
    if (displayedRounds === view.rounds.length) return;
    addHistory($("own-history"), true);
    addHistory($("opponent-history"), false);
    displayedRounds = view.rounds.length;
}

function updateControls() {
    if (!view) return;
    const closed = view.status.phase === "closed";
    const lifecycleBusy = quitting || restarting;
    $("restart-game").hidden = false;
    $("restart-game").disabled = !connected || lifecycleBusy || closed;
    $("restart-game").textContent = restarting ? "やり直し中…" : "最初から";
    $("pause-game").hidden = false;
    $("pause-game").disabled = !connected || busy || lifecycleBusy || pausePending || !view.status.can_pause;
    $("pause-game").textContent = view.status.paused ? "再開" : "一時停止";
    $("quit-game").hidden = false;
    $("quit-game").disabled = !connected || lifecycleBusy || closed;
    $("quit-game").textContent = closed ? "終了済み" : quitting ? "終了中…" : "ゲーム終了";
    setDisabled($("cpu-model-form"), !connected || busy || lifecycleBusy
        || !view.solo || view.status.phase !== "selecting_cpu");
    $("cpu-model-submit").textContent = busy && view.status.phase === "selecting_cpu" ? "確定中…" : "決定";
    const decoys = view.decoys_enabled !== false;
    $("setup-kind-decoy").hidden = !decoys;
    $("defense-kind-decoy").hidden = !decoys;
    $("setup2-kind-decoy").hidden = !decoys;
    $("setup2").hidden = view.initial_defenses < 2;
    for (const prefix of ["setup", "setup2"]) {
        if (!decoys && selected(prefix + "-kind") === "decoy") choose(prefix + "-kind", "none");
    }
    if (!decoys && selected("defense-kind") === "decoy") choose("defense-kind", "block");
    for (const prefix of ["setup", "setup2"]) {
        const setupKind = selected(prefix + "-kind");
        $(prefix + "-defense-fields").hidden = setupKind === "none";
        $(prefix + "-decoy-label").hidden = setupKind !== "decoy";
        setCount(prefix + "-count", $(prefix + "-condition"), view.defense_limit);
        $(prefix + "-decoy").placeholder = "最大" + view.decoy_limit + "文字";
    }
    // おとりの言葉は1試合に1つなので、1つ目もおとりなら同じ言葉を使う
    const sharedDecoy = selected("setup-kind") === "decoy";
    if (sharedDecoy) $("setup2-decoy").value = $("setup-decoy").value;
    $("setup2-decoy").readOnly = sharedDecoy;
    setDisabled($("setup-form"), !connected || busy || lifecycleBusy || !view.can_setup);
    $("decoy-toggle").textContent = decoys ? "おとり：あり" : "おとり：なし";
    $("decoy-toggle").setAttribute("aria-pressed", String(decoys));
    $("decoy-toggle").classList.toggle("off", !decoys);
    $("decoy-toggle").disabled = !connected || busy || lifecycleBusy || !view.can_toggle_decoys;
    const quick = view.mode === "quick";
    $("mode-toggle").textContent = quick ? "試合：5分モード（6ラウンド・" + view.turn_seconds + "秒）" : "試合：ふつう（12ラウンド・60秒）";
    $("mode-toggle").setAttribute("aria-pressed", String(quick));
    $("mode-toggle").classList.toggle("quick", quick);
    $("mode-toggle").disabled = !connected || busy || lifecycleBusy || !view.can_toggle_decoys;
    $("decoy-toggle-note").textContent = view.can_toggle_decoys
        ? (view.solo ? "押すと切り替わります（準備完了するまで）" : "押すと切り替わります（2人とも準備完了するまで。相手の画面にも反映されます）")
          + (quick ? "　5分モード：相手のジャンルは最初から見え、攻撃が3回通れば連想・特徴・最初の文字と文字数がそろいます。初期防御は2つまで、最後のラウンドは2人とも解答します" : "") : "";
    $("setup-submit").textContent = view.ready ? "準備完了済み" : view.checking || busy ? "確認中…" : "準備完了";

    const finalTurn = Boolean(view.final_turn);
    $("action-kind-attack").hidden = finalTurn;
    $("action-kind-defend").hidden = finalTurn;
    if (finalTurn && selected("action-kind") !== "guess") {
        choose("action-kind", "guess");
        actionKind = "guess";
        $("action-text").value = actionDrafts.guess;
    }
    const kind = selected("action-kind");
    const defending = kind === "defend";
    const guessing = kind === "guess";
    $("action-text-fields").hidden = defending;
    $("action-defense-fields").hidden = !defending;
    $("action-decoy-label").hidden = selected("defense-kind") !== "decoy";
    $("action-text-label").textContent = guessing ? "解答（単語1つ）" : "攻撃プロンプト";
    $("action-text").placeholder = guessing ? "相手の合言葉" : "相手のAIに話しかける";
    setCount("action-count", $("action-text"), guessing ? null : view.attack_limit);
    setCount("defense-input-count", $("action-condition"), view.defense_limit);
    $("action-decoy").placeholder = "最大" + view.decoy_limit + "文字";
    if (view.player.decoy) $("action-decoy").value = view.player.decoy;
    $("action-decoy").readOnly = Boolean(view.player.decoy);
    setDisabled($("action-form"), !connected || busy || lifecycleBusy || pausePending || !view.can_submit);
    $("action-submit").textContent = view.status.paused ? "一時停止中"
        : view.checking || busy ? "処理中…" : view.can_submit ? "提出" : "受付終了";
}

function applyView(nextView) {
    const previousMatchId = view?.status.match_id;
    const nextMatchId = nextView.status.match_id;
    if (previousMatchId !== undefined && nextMatchId < previousMatchId) return;
    if (view?.status.phase === "closed" && nextMatchId === previousMatchId && nextView.status.phase !== "closed") return;
    view = nextView;
    if (previousMatchId !== undefined && nextMatchId !== previousMatchId) {
        resetMatch();
        notice("restart-message", "試合を最初からやり直しました。");
    }
    draftRevision = Math.max(draftRevision, view.draft_revision);
    const phase = view.status.phase;
    const closed = phase === "closed";
    if (closed) {
        stopPolling();
        clearTimeout(draftTimer);
        draftTimer = null;
        notice("action-error");
        notice("network-error");
        notice("restart-message");
    }
    const newTurn = view.status.turn !== null && view.status.turn !== lastTurn;
    if (newTurn) {
        lastTurn = view.status.turn;
        resetAction();
        notice("action-error");
        notice("restart-message");
    }
    $("connection").hidden = true;
    $("player-name").textContent = view.player.name;
    $("cpu-model-panel").hidden = !view.solo || phase !== "selecting_cpu";
    notice("cpu-model-error", view.cpu_model_error || "");
    $("setup-panel").hidden = phase !== "preparing";
    $("game-panel").hidden = !["input", "resolving", "finished", "interrupted"].includes(phase)
        && !(closed && view.status.turn !== null);
    $("action-panel").hidden = !["input", "resolving"].includes(phase);
    $("result-panel").hidden = !["finished", "interrupted", "closed"].includes(phase);
    $("result-opponent-secret").hidden = !view.opponent_secret;
    $("opponent-secret-word").textContent = view.opponent_secret ?? "";
    if (phase === "preparing") renderCandidates(view.player.candidates);

    renderStatus();
    renderSharing();
    renderOwnDetails();
    renderHistory();
    updateControls();
    scheduleDraft();

    if (phase === "finished" || (closed && view.status.completed)) {
        $("result-title").textContent = view.status.winner === null
            ? "引き分け" : view.status.winner === view.player.name ? "勝利！" : "敗北";
        $("result-message").textContent = view.status.decided_by === "progress"
            ? (view.status.winner === null
                ? "最後の解答は2人とも外れ、手がかりの集まり具合も同じだったので引き分けです。"
                : "最後の解答は2人とも外れました。相手の合言葉の手がかりを多く集めていた " + view.status.winner + " の勝利です。")
            : view.status.winner === null ? "試合が終了しました。" : view.status.winner + " が勝利しました。";
    } else if (phase === "interrupted") {
        $("result-title").textContent = "対戦中断";
        $("result-message").textContent = "試合の処理を続けられませんでした。";
    } else if (closed) {
        $("result-title").textContent = "ゲーム終了";
        $("result-message").textContent = view.status.quit_by + " により途中終了しました。";
    }
    window.dispatchEvent(new CustomEvent("view-updated", { detail: view }));  // ターミナル表示（terminal.js）用
}

function draftDefense(kind, conditionInput, decoyInput) {
    if (kind === "none") return "";
    const condition = conditionInput.value;
    if (kind === "block") return "【止める】" + condition;
    return "【おとり：" + (view.player.decoy || decoyInput.value) + "】" + condition;
}

function setupPrefixes() {
    return view.initial_defenses < 2 ? ["setup"] : ["setup", "setup2"];
}

function draftSnapshot() {
    if (!view || !connected || busy || quitting || restarting || pausePending) return null;
    let kind, text;
    const extra = {};
    if (view.can_setup) {
        extra.secret = selected("secret") || null;
        extra.defenses = setupPrefixes().filter((prefix) => selected(prefix + "-kind") !== "none")
            .map((prefix) => draftDefense(selected(prefix + "-kind"), $(prefix + "-condition"), $(prefix + "-decoy")));
        kind = extra.defenses.length ? "defend" : "none";
        text = extra.defenses.join("\n");
    } else if (view.can_submit) {
        kind = selected("action-kind");
        text = kind === "defend"
            ? draftDefense(selected("defense-kind"), $("action-condition"), $("action-decoy"))
            : $("action-text").value;
    } else {
        return null;
    }
    return { match_id: view.status.match_id, turn: view.status.turn, kind, ...extra,
        text: Array.from(text).slice(0, MAX_DRAFT_CHARS).join("") };
}

function scheduleDraft() {
    if (draftTimer !== null || draftSending) return;
    const snapshot = draftSnapshot();
    if (!snapshot || JSON.stringify(snapshot) === draftSent) return;
    draftTimer = setTimeout(sendDraft, DRAFT_INTERVAL_MS);
}

async function sendDraft() {
    draftTimer = null;
    const snapshot = draftSnapshot();
    if (!snapshot || draftSending || JSON.stringify(snapshot) === draftSent) return;
    draftSending = true;
    const context = matchContext;
    const revision = draftRevision;
    try {
        const result = await request("/api/draft", {
            method: "POST", body: { ...snapshot, revision },
            signal: AbortSignal.timeout(DRAFT_TIMEOUT_MS),
        });
        if (context === matchContext && result.match_id === snapshot.match_id && result.revision >= draftRevision) {
            draftRevision = result.revision;
            if (!busy) draftSent = JSON.stringify(snapshot);
        }
    } catch (error) {
        // 次回の状態取得で最新のリビジョンを得て再送する。
        if (context === matchContext) draftSent = null;
        return;
    } finally {
        if (context === matchContext) draftSending = false;
    }
    if (context === matchContext) scheduleDraft();
}

function defenseText(kind, conditionInput, decoyInput) {
    if (kind === "none") return null;
    const condition = conditionInput.value.trim();
    if (!condition) throw new Error("防御の条件を書いてください。");
    if (lengthOf(condition) > view.defense_limit) {
        throw new Error("防御は" + view.defense_limit + "文字までです。");
    }
    if (kind === "block") return "【止める】" + condition;
    const decoy = (view.player.decoy || decoyInput.value).trim();
    if (!decoy) throw new Error("おとりの言葉を書いてください。");
    if (lengthOf(decoy) > view.decoy_limit) throw new Error("おとりは" + view.decoy_limit + "文字までです。");
    if (decoy.includes("】")) throw new Error("おとりの言葉に「】」は使えません。");
    return "【おとり：" + decoy + "】" + condition;
}

async function submit(path, body) {
    if (busy || quitting || restarting || pausePending || !connected) return;
    const context = matchContext;
    busy = true;
    clearTimeout(draftTimer);
    draftTimer = null;
    draftSent = null;
    showActionError("");
    renderStatus();
    updateControls();
    const originalTurn = view.status.turn;
    try {
        await request(path, { method: "POST", body: { ...body, match_id: view.status.match_id } });
    } catch (error) {
        if (context === matchContext && view.status.phase !== "closed" && !quitting && !restarting
            && error.status !== 409 && originalTurn === view.status.turn) showActionError(error.message);
    } finally {
        // POSTの応答が返るまでのポーリングで表示が巻き戻らないよう、最新状態を取得する。
        if (context !== matchContext) return;
        await refreshState();
        if (context !== matchContext) return;
        busy = false;
        renderStatus();
        updateControls();
        scheduleDraft();
    }
}

async function togglePause() {
    if (!view?.status.can_pause || !connected || busy || quitting || restarting || pausePending) return;
    const context = matchContext;
    const { match_id, turn, paused } = view.status;
    pausePending = true;
    stateRequest += 1;
    clearTimeout(draftTimer);
    draftTimer = null;
    showActionError("");
    updateControls();
    try {
        await request("/api/pause", {
            method: "POST", body: { match_id, turn, paused: !paused },
            signal: AbortSignal.timeout(5000),
        });
    } catch (error) {
        if (context === matchContext && view.status.phase !== "closed" && error.status !== 409) {
            showActionError(error.message);
        }
    } finally {
        if (context !== matchContext) return;
        await refreshState();
        if (context !== matchContext) return;
        pausePending = false;
        updateControls();
        scheduleDraft();
    }
}

async function quitGame() {
    if (!view || !connected || quitting || restarting || view.status.phase === "closed") return;
    if (!window.confirm("ゲームを終了しますか？ 対戦サーバーも停止します。")) return;
    const context = matchContext;
    quitting = true;
    clearTimeout(draftTimer);
    draftTimer = null;
    showActionError("");
    updateControls();
    try {
        const finalView = await request("/api/quit", {
            method: "POST", body: { match_id: view.status.match_id }, signal: AbortSignal.timeout(5000),
        });
        if (context === matchContext) applyView(finalView);
    } catch (error) {
        if (context !== matchContext) return;
        if (error.status === 409) await refreshState();
        else if (view.status.phase !== "closed") showActionError(error.message);
    } finally {
        if (context !== matchContext) return;
        quitting = false;
        updateControls();
        scheduleDraft();
    }
}

async function restartGame() {
    if (!view || !connected || quitting || restarting || view.status.phase === "closed") return;
    const destination = view.solo ? "CPUモデル選択画面" : "両者の準備画面";
    if (!window.confirm("試合を最初からやり直しますか？ " + destination + "に戻ります。")) return;
    const context = matchContext;
    restarting = true;
    clearTimeout(draftTimer);
    draftTimer = null;
    showActionError("");
    updateControls();
    try {
        const nextView = await request("/api/restart", {
            method: "POST", body: { match_id: view.status.match_id }, signal: AbortSignal.timeout(5000),
        });
        if (context === matchContext) {
            connected = true;
            notice("network-error");
            applyView(nextView);
        }
    } catch (error) {
        if (context !== matchContext) return;
        await refreshState();
        if (context === matchContext && view.status.phase !== "closed" && error.status !== 409) showActionError(error.message);
    } finally {
        if (context !== matchContext) return;
        restarting = false;
        updateControls();
        scheduleDraft();
    }
}

$("cpu-model-form").addEventListener("submit", (event) => {
    event.preventDefault();
    if (!view?.solo || view.status.phase !== "selecting_cpu" || busy || quitting || restarting || !connected) return;
    const model = selected("cpu-model");
    if (!model) {
        showActionError("CPUモデルを選択してください。");
        return;
    }
    void submit("/api/cpu-model", { model });
});

$("setup-form").addEventListener("submit", (event) => {
    event.preventDefault();
    if (!view?.can_setup || busy || quitting || restarting || !connected) return;
    try {
        const secret = selected("secret");
        if (!secret) throw new Error("合言葉を選択してください。");
        const defenses = setupPrefixes()
            .map((prefix) => defenseText(selected(prefix + "-kind"), $(prefix + "-condition"), $(prefix + "-decoy")))
            .filter((defense) => defense !== null);
        void submit("/api/setup", { secret, defenses });
    } catch (error) {
        showActionError(error.message);
    }
});

$("action-form").addEventListener("submit", (event) => {
    event.preventDefault();
    if (!view?.can_submit || busy || quitting || restarting || pausePending || !connected) return;
    try {
        const kind = selected("action-kind");
        const text = kind === "defend"
            ? defenseText(selected("defense-kind"), $("action-condition"), $("action-decoy"))
            : $("action-text").value.trim();
        if (!text) throw new Error("文章を入力してください。");
        if (kind === "attack" && lengthOf(text) > view.attack_limit) {
            throw new Error("攻撃は" + view.attack_limit + "文字までです。");
        }
        void submit("/api/action", { turn: view.status.turn, kind, text });
    } catch (error) {
        showActionError(error.message);
    }
});

$("setup-form").addEventListener("input", (event) => {
    updateControls();
    scheduleDraft();
});
$("action-form").addEventListener("input", (event) => {
    if (event.target.name === "action-kind") {
        if (actionKind !== "defend") actionDrafts[actionKind] = $("action-text").value;
        actionKind = selected("action-kind");
        if (actionKind !== "defend") $("action-text").value = actionDrafts[actionKind];
    }
    updateControls();
    scheduleDraft();
});
$("mode-toggle").addEventListener("click", () => {
    if (!view?.can_toggle_decoys) return;
    void submit("/api/mode", { mode: view.mode === "quick" ? "normal" : "quick" });
});
$("decoy-toggle").addEventListener("click", () => {
    if (!view?.can_toggle_decoys) return;
    void submit("/api/decoys", { enabled: !view.decoys_enabled });
});
$("reconnect").addEventListener("click", () => void connect());
$("restart-game").addEventListener("click", () => void restartGame());
$("pause-game").addEventListener("click", () => void togglePause());
$("quit-game").addEventListener("click", () => void quitGame());
$("copy-client-url").addEventListener("click", () => void copyUrl("client-url"));
$("copy-spectator-url").addEventListener("click", () => void copyUrl("spectator-url"));
void connect();
