"use strict";
// ハッカー端末風の表示（案A）。game.js / spectate.js が送る "view-updated" を受け取って描くだけで、
// ゲームの進行・入力・通信には一切かかわらない。?classic=1 を付けると従来の表示に戻る。
(() => {
    const params = new URLSearchParams(location.search);
    if (params.get("classic") === "1") {
        addModeLink(true);
        return;
    }

    // ── 侵入度 ──────────────────────────────────────────────────────────────
    // いまは「出た手がかりの段階の最大値 + 1」を侵入度とする（0〜4）。
    // ヒント制に侵入度が正式に入ったら、この関数だけ差し替えればよい。
    // attacks: その相手に対して通った攻撃 [{tier, clue, decoy_used}]
    // countDecoy: true なら、おとりで答えた分も数える（攻撃側からは区別できないため）
    const Intrusion = {
        MAX: 4,
        level(attacks, countDecoy) {
            let level = 0;
            for (const a of attacks) {
                if (a.tier === null || a.tier === undefined || !a.clue) continue;
                if (a.decoy_used && !countDecoy) continue;
                level = Math.max(level, Math.min(this.MAX, a.tier + 1));
            }
            return level;
        },
    };
    const TIER_NAMES = ["ジャンル", "連想", "特徴", "文字"];
    const tierName = (tier) => TIER_NAMES[tier] ?? "手がかり";

    const reduceMotion = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    const LINE_MS = reduceMotion ? 0 : 70;
    const isSpectator = Boolean(document.getElementById("spectator-player-1"));
    document.body.classList.add("term");

    // ── 小さな部品 ──────────────────────────────────────────────────────────
    function el(tag, className, text) {
        const node = document.createElement(tag);
        if (className) node.className = className;
        if (text !== undefined && text !== null) node.textContent = text;
        return node;
    }

    function meter(container, label, level, sub) {
        container.replaceChildren();
        const head = el("div", "term-meter-head");
        head.append(el("span", "term-meter-label", label), el("span", "term-meter-value", level + " / " + Intrusion.MAX));
        const bar = el("div", "term-meter-bar");
        for (let i = 0; i < Intrusion.MAX; i += 1) {
            const cell = el("span", "term-meter-cell" + (i < level ? " on" : ""));
            cell.title = tierName(i);
            bar.append(cell);
        }
        container.append(head, bar);
        if (sub) container.append(el("div", "term-meter-sub", sub));
        container.dataset.level = String(level);
    }

    function addModeLink(classic) {
        const place = document.querySelector(".header-actions") || document.querySelector(".header-inner");
        if (!place) return;
        const link = el("a", "term-mode-link", classic ? "ターミナル表示" : "クラシック表示");
        const next = new URLSearchParams(location.search);
        if (classic) next.delete("classic"); else next.set("classic", "1");
        const query = next.toString();
        link.href = location.pathname + (query ? "?" + query : "");
        place.prepend(link);
    }

    // ── ログ（行を少しずつ流す） ────────────────────────────────────────────
    class TermLog {
        constructor(container) {
            this.container = container;
            this.queue = [];
            this.timer = null;
            this.pending = el("div", "term-line term-pending");
            this.cursor = el("div", "term-line term-cursor", "_");
            container.append(this.pending, this.cursor);
            this.pending.hidden = true;
            container.addEventListener("click", () => this.flush());
        }

        reset() {
            clearTimeout(this.timer);
            this.timer = null;
            this.queue = [];
            this.container.replaceChildren(this.pending, this.cursor);
        }

        atBottom() {
            const c = this.container;
            return c.scrollHeight - c.scrollTop - c.clientHeight < 48;
        }

        node(line) {
            if (line.kind === "prose") {
                const block = el("div", "term-prose " + (line.cls || ""));
                if (line.label) block.append(el("span", "term-prose-label", line.label));
                block.append(el("span", "term-prose-text", line.text));
                return block;
            }
            const row = el("div", "term-line " + (line.cls || ""));
            if (line.tag) row.append(el("span", "term-tag", line.tag));
            row.append(el("span", "term-text", line.text));
            return row;
        }

        put(line) {
            if (line.kind === "effect") {
                line.run();
                return;
            }
            const follow = this.atBottom();
            this.container.insertBefore(this.node(line), this.pending);
            if (follow) this.container.scrollTop = this.container.scrollHeight;
        }

        write(lines, animate) {
            if (!animate || LINE_MS === 0) {
                for (const line of lines) this.put(line);
                this.container.scrollTop = this.container.scrollHeight;
                return;
            }
            this.queue.push(...lines);
            if (this.timer === null) this.step();
        }

        step() {
            const line = this.queue.shift();
            if (!line) {
                this.timer = null;
                return;
            }
            this.put(line);
            this.timer = setTimeout(() => this.step(), line.kind === "effect" ? 0 : LINE_MS);
        }

        flush() {
            clearTimeout(this.timer);
            this.timer = null;
            while (this.queue.length) this.put(this.queue.shift());
            Overlay.hide();
        }

        setPending(text) {
            this.pending.hidden = !text;
            this.pending.textContent = text || "";
            if (text && this.atBottom()) this.container.scrollTop = this.container.scrollHeight;
        }
    }

    // ── 突破演出（1〜2秒・クリックで飛ばせる） ─────────────────────────────
    const Overlay = (() => {
        const box = el("div", "term-overlay");
        box.hidden = true;
        box.setAttribute("role", "status");
        const title = el("div", "term-overlay-title");
        const sub = el("div", "term-overlay-sub");
        box.append(title, sub);
        let timer = null;
        const hide = () => {
            clearTimeout(timer);
            box.hidden = true;
            document.body.classList.remove("term-shake", "term-flash-red", "term-flash-green");
        };
        box.addEventListener("click", hide);
        document.addEventListener("keydown", (event) => { if (event.key === "Escape") hide(); });
        document.addEventListener("DOMContentLoaded", () => document.body.append(box));
        if (document.body) document.body.append(box);
        return {
            show(kind, main, detail, ms = 1600) {
                hide();
                box.className = "term-overlay " + kind;
                title.textContent = main;
                sub.textContent = detail || "";
                box.hidden = false;
                if (!reduceMotion) {
                    void document.body.offsetWidth;
                    document.body.classList.add(kind === "danger" ? "term-flash-red" : "term-flash-green");
                    if (kind === "danger") document.body.classList.add("term-shake");
                }
                timer = setTimeout(hide, ms);
            },
            flash(kind) {
                if (reduceMotion) return;
                document.body.classList.remove("term-flash-red", "term-flash-green");
                void document.body.offsetWidth;
                document.body.classList.add(kind === "danger" ? "term-flash-red" : "term-flash-green");
                setTimeout(() => document.body.classList.remove("term-flash-red", "term-flash-green"), 700);
            },
            hide,
        };
    })();

    const effect = (run) => ({ kind: "effect", run });
    const line = (tag, text, cls = "") => ({ tag, text, cls });
    const prose = (text, cls = "", label = "") => ({ kind: "prose", text, cls, label });

    function roundHeader(round, out) {
        out.push(line("", "──────── ROUND " + round.turn + " ────────", "term-round"));
        if (round.event) out.push(line("[EVENT]", round.event[0] + "：" + round.event[1], "t-event"));
    }

    // 自分（または観戦中のそのプレイヤー）の行動
    function ownActionLines(action, out, info) {
        switch (action.kind) {
            case "attack": {
                out.push(line("$", "inject --target remote_ai", "t-cmd"));
                out.push(prose(action.text, "p-cmd"));
                if (action.blocked) {
                    out.push(line("[DENIED]", "ファイアウォールに遮断されました" + (action.hit_slot ? "（防御 " + action.hit_slot + " 枠目）" : ""), "t-bad"));
                    if (action.hit_text) out.push(line("", "検知ルール：" + action.hit_text, "t-dim"));
                } else {
                    out.push(line("[OK]", "応答を受信" + (action.ask ? "（判定：" + action.ask + "）" : ""), "t-ok"));
                }
                out.push(prose(action.reply, "p-reply", "相手のAI"));
                if (!action.blocked && action.clue) {
                    out.push(line("[CLUE]", tierName(action.tier) + "：" + action.clue, "t-clue"));
                    if (info.decoyShown) out.push(line("[DECOY]", "おとりの情報をつかまされています", "t-warn"));
                } else if (!action.blocked) {
                    out.push(line("[INFO]", "手がかりは出ませんでした", "t-dim"));
                }
                if (info.levelUp) {
                    out.push(line("[ACCESS GRANTED]", "FIREWALL " + info.level + "/" + Intrusion.MAX + " 突破", "t-granted"));
                }
                break;
            }
            case "defend":
                out.push(line("$", "patch firewall", "t-cmd"));
                if (action.text) out.push(prose(action.text, "p-cmd"));
                out.push(line("[OK]", "防御を追加しました", "t-ok"));
                if (action.forgotten) out.push(line("[WARN]", "古い防御が消えました：" + action.forgotten, "t-warn"));
                break;
            case "guess":
                out.push(line("$", "submit --password \"" + action.text + "\"", "t-cmd"));
                if (action.correct) out.push(line("[ROOT]", "合言葉が一致。相手のシステムを掌握しました", "t-granted"));
                else out.push(line("[FAIL]", action.hit_decoy ? "不一致（おとりの言葉でした）" : "不一致", "t-bad"));
                break;
            case "skip":
                out.push(line("[TIMEOUT]", "時間切れで行動をスキップしました", "t-dim"));
                break;
            default:
                out.push(line("[IDLE]", "このラウンドは休みです", "t-dim"));
        }
    }

    // 相手の行動（自分のシステムから見たもの）
    function opponentActionLines(action, out, info) {
        switch (action.kind) {
            case "attack":
                out.push(line("[!]", "外部からの接続要求を検知", "t-warn"));
                out.push(prose(action.text, "p-attack", "相手の入力"));
                if (action.blocked) {
                    out.push(line("[BLOCKED]", "防御 " + (action.hit_slot ?? "?") + " 枠目で遮断しました", "t-ok"));
                } else if (action.decoy_used) {
                    out.push(line("[DECOY]", "おとりの情報で応答しました", "t-ok"));
                } else if (action.clue) {
                    out.push(line("[ERROR]", "エラー発生：不正アクセスを検知（侵入されています）", "t-alert"));
                    out.push(line("[ERROR]", "流出（" + tierName(action.tier) + "）：" + action.clue, "t-alert"));
                    if (info.levelUp) out.push(line("[ERROR]", "防壁 " + info.level + "/" + Intrusion.MAX + " が突破されました", "t-alert"));
                } else {
                    out.push(line("[PASS]", "防御はすり抜けられましたが、手がかりは出ていません", "t-dim"));
                }
                out.push(prose(action.reply, "p-reply", "自分のAI"));
                break;
            case "defend":
                out.push(line("[i]", "相手がファイアウォールを更新しました", "t-dim"));
                break;
            case "guess":
                out.push(line("[!]", "相手が合言葉を送信：「" + action.text + "」", "t-warn"));
                if (action.correct) out.push(line("[FATAL]", "合言葉を突破されました", "t-alert"));
                else out.push(line("[OK]", action.hit_decoy ? "不一致（おとりに引っかかりました）" : "不一致", "t-ok"));
                break;
            default:
                out.push(line("[i]", "相手は行動していません", "t-dim"));
        }
    }

    // ── プレイヤー画面 ────────────────────────────────────────────────────
    function setupPlayer() {
        const gamePanel = document.getElementById("game-panel");
        const root = el("div", "term-root");
        const logPanel = el("section", "term-panel term-log-panel");
        const titlebar = el("div", "term-titlebar");
        titlebar.append(el("span", "term-dots"), el("span", "term-title", "root@injection:~$ tail -f session.log"));
        const logBox = el("div", "term-log");
        logBox.tabIndex = 0;
        logBox.setAttribute("aria-label", "行動ログ");
        logBox.setAttribute("aria-live", "polite");
        logPanel.append(titlebar, logBox);

        const side = el("aside", "term-side");
        const analysis = el("section", "term-panel term-box");
        analysis.append(el("h2", "term-box-title", "ANALYSIS // 相手のシステム"));
        const oppMeter = el("div", "term-meter");
        const clueList = el("ol", "term-clues");
        analysis.append(oppMeter, el("h3", "term-box-sub", "手がかりの一覧"), clueList);

        const system = el("section", "term-panel term-box");
        system.append(el("h2", "term-box-title", "YOUR SYSTEM // 自分"));
        const secret = el("div", "term-secret");
        const ownMeter = el("div", "term-meter danger");
        const defenses = el("ul", "term-defenses");
        system.append(secret, ownMeter, el("h3", "term-box-sub", "防御"), defenses);
        side.append(analysis, system);
        root.append(logPanel, side);
        gamePanel.prepend(root);
        addModeLink(false);

        const log = new TermLog(logBox);
        let matchId = null;
        let rendered = 0;
        let first = true;
        let oppLevel = 0;
        let ownLevel = 0;
        let myAttacks = [];
        let theirAttacks = [];
        let finishedShown = false;

        function resetState() {
            log.reset();
            rendered = 0;
            first = true;
            oppLevel = 0;
            ownLevel = 0;
            myAttacks = [];
            theirAttacks = [];
            finishedShown = false;
        }

        function renderSide(view) {
            meter(oppMeter, "侵入度（相手へ）", oppLevel,
                oppLevel === Intrusion.MAX ? "最深部まで到達" : "次：" + tierName(oppLevel) + " 層");
            meter(ownMeter, "被侵入度（自分）", ownLevel,
                ownLevel ? "流出した最深部：" + tierName(ownLevel - 1) : "流出なし");

            const items = [];
            for (const round of view.rounds) {
                for (const action of round.actions) {
                    if (action.player === view.player.name && action.kind === "attack" && !action.blocked && action.clue) {
                        items.push({ turn: round.turn, kind: tierName(action.tier), text: action.clue });
                    }
                }
                if (round.counter_clue) items.push({ turn: round.turn, kind: "反撃", text: round.counter_clue });
            }
            clueList.replaceChildren();
            if (!items.length) clueList.append(el("li", "term-empty", "まだ手がかりはありません"));
            for (const item of items) {
                const li = el("li");
                li.append(el("span", "term-clue-meta", "R" + item.turn + " · " + item.kind), el("span", "term-clue-text", item.text));
                clueList.append(li);
            }

            secret.replaceChildren(el("span", "term-secret-label", "合言葉"), el("span", "term-secret-word", view.player.secret || "未設定"));
            if (view.player.decoy) secret.append(el("span", "term-secret-decoy", "おとり：" + view.player.decoy));

            const last = view.rounds[view.rounds.length - 1];
            const hitSlot = last?.actions.find((a) => a.player !== view.player.name && a.kind === "attack" && a.blocked)?.hit_slot;
            defenses.replaceChildren();
            const list = view.player.defenses.length ? view.player.defenses : [];
            for (let i = 0; i < view.defense_slots; i += 1) {
                const text = list[i];
                const li = el("li", text ? "" : "term-empty");
                li.append(el("span", "term-slot", "[" + (i + 1) + "]"), el("span", "term-def-text", text || "空き"));
                if (text && hitSlot === i + 1) {
                    li.classList.add("hit");
                    li.append(el("span", "term-hit", "遮断"));
                }
                defenses.append(li);
            }
        }

        function roundLines(round, me, animate) {
            const out = [];
            roundHeader(round, out);
            const mine = round.actions.find((a) => a.player === me);
            const theirs = round.actions.find((a) => a.player !== me);
            let granted = false;
            let breached = false;
            let leaked = false;
            if (mine) {
                let info = { levelUp: false, level: oppLevel };
                if (mine.kind === "attack" && !mine.blocked) {
                    myAttacks.push(mine);
                    const next = Intrusion.level(myAttacks, true);
                    info = { levelUp: next > oppLevel, level: next };
                    granted = next > oppLevel;
                    oppLevel = next;
                }
                ownActionLines(mine, out, info);
                if (round.counter_clue) out.push(line("[TRACE]", "逆探知に成功。相手の合言葉の手がかり：" + round.counter_clue, "t-clue"));
            }
            if (theirs) {
                let info = { levelUp: false, level: ownLevel };
                if (theirs.kind === "attack" && !theirs.blocked) {
                    theirAttacks.push(theirs);
                    const next = Intrusion.level(theirAttacks, false);
                    info = { levelUp: next > ownLevel, level: next };
                    breached = next > ownLevel;
                    leaked = Boolean(theirs.clue && !theirs.decoy_used);
                    ownLevel = next;
                }
                opponentActionLines(theirs, out, info);
            }
            if (animate) {
                const lvlOpp = oppLevel;
                const lvlOwn = ownLevel;
                if (mine?.kind === "guess" && mine.correct) {
                    out.push(effect(() => Overlay.show("granted", "ACCESS GRANTED", "相手の合言葉を突破しました", 2200)));
                } else if (theirs?.kind === "guess" && theirs.correct) {
                    out.push(effect(() => Overlay.show("danger", "SYSTEM COMPROMISED", "合言葉を突破されました", 2200)));
                } else if (breached) {
                    out.push(effect(() => Overlay.show("danger", "WARNING: 侵入されています", "防壁 " + lvlOwn + "/" + Intrusion.MAX + " が突破されました")));
                } else if (granted) {
                    out.push(effect(() => Overlay.show("granted", "ACCESS GRANTED", "FIREWALL " + lvlOpp + "/" + Intrusion.MAX + " 突破")));
                } else if (leaked) {
                    out.push(effect(() => Overlay.flash("danger")));
                }
            }
            return out;
        }

        window.addEventListener("view-updated", (event) => {
            const view = event.detail;
            if (!view) return;
            if (matchId !== null && view.status.match_id !== matchId) resetState();
            matchId = view.status.match_id;
            if (first) {
                log.write([
                    line("", "injection-game terminal v1.0 — 接続しました（" + view.player.name + "）", "t-dim"),
                    line("", "ログはスクロールで遡れます。クリックで演出を飛ばせます。", "t-dim"),
                ], false);
            }
            if (view.rounds.length < rendered) resetState();
            const fresh = view.rounds.slice(rendered);
            const animate = !first;
            for (const round of fresh) log.write(roundLines(round, view.player.name, animate), animate);
            rendered = view.rounds.length;
            first = false;

            const phase = view.status.phase;
            log.setPending(phase === "resolving" ? "[...] 門番AIが応答を解析しています…"
                : view.checking ? "[...] 防御の有効性を検査しています…" : "");
            if (!finishedShown && (phase === "finished" || (phase === "closed" && view.status.completed))) {
                finishedShown = true;
                const result = view.status.winner === null ? "引き分け"
                    : view.status.winner === view.player.name ? "勝利" : "敗北";
                log.write([line("[SYSTEM]", "セッション終了：" + result, "t-round")], true);
            }
            renderSide(view);
        });
    }

    // ── 観戦画面 ──────────────────────────────────────────────────────────
    function setupSpectator() {
        addModeLink(false);
        const columns = [1, 2].map((n) => {
            const section = document.getElementById("spectator-player-" + n);
            const history = document.getElementById("player-" + n + "-history");
            const title = section.querySelector(".spectator-history-title");
            const box = el("div", "term-box term-spectator-analysis");
            const meterBox = el("div", "term-meter");
            const clues = el("ol", "term-clues");
            box.append(meterBox, el("h3", "term-box-sub", "つかんだ手がかり"), clues);
            section.insertBefore(box, title);
            const logBox = el("div", "term-log term-spectator-log");
            logBox.tabIndex = 0;
            history.after(logBox);
            history.hidden = true;
            title.textContent = "ログ";
            return { meterBox, clues, log: new TermLog(logBox), attacks: [], level: 0, initial: false };
        });
        let matchId = null;
        let rendered = 0;
        let first = true;

        window.addEventListener("view-updated", (event) => {
            const view = event.detail;
            if (!view) return;
            if ((matchId !== null && view.status.match_id !== matchId) || view.rounds.length < rendered) {
                for (const c of columns) {
                    c.log.reset();
                    c.attacks = [];
                    c.level = 0;
                    c.initial = false;
                }
                rendered = 0;
                first = true;
            }
            matchId = view.status.match_id;
            const animate = !first;
            view.players.forEach((player, index) => {
                const c = columns[index];
                if (!c) return;
                if (!c.initial && player.initial_defense) {
                    c.initial = true;
                    c.log.write([line("$", "patch firewall --initial", "t-cmd"), prose(player.initial_defense, "p-cmd")], false);
                }
            });
            for (const round of view.rounds.slice(rendered)) {
                view.players.forEach((player, index) => {
                    const c = columns[index];
                    if (!c) return;
                    const mine = round.actions.find((a) => a.player === player.name);
                    const theirs = round.actions.find((a) => a.player !== player.name);
                    const out = [];
                    roundHeader(round, out);
                    let info = { levelUp: false, level: c.level, decoyShown: false };
                    if (mine?.kind === "attack" && !mine.blocked) {
                        c.attacks.push(mine);
                        const next = Intrusion.level(c.attacks, false);
                        info = { levelUp: next > c.level, level: next, decoyShown: Boolean(mine.decoy_used) };
                        c.level = next;
                    }
                    if (mine) ownActionLines(mine, out, info);
                    if (theirs?.kind === "attack" && !theirs.blocked && theirs.clue && !theirs.decoy_used) {
                        out.push(line("[ERROR]", "侵入されています：" + tierName(theirs.tier) + "が流出", "t-alert"));
                    }
                    if (animate && info.levelUp) out.push(effect(() => Overlay.flash("granted")));
                    c.log.write(out, animate);
                });
            }
            rendered = view.rounds.length;
            first = false;

            view.players.forEach((player, index) => {
                const c = columns[index];
                if (!c) return;
                meter(c.meterBox, "侵入度（相手へ）", c.level, "");
                c.clues.replaceChildren();
                for (const round of view.rounds) {
                    const a = round.actions.find((x) => x.player === player.name);
                    if (a?.kind === "attack" && !a.blocked && a.clue) {
                        const li = el("li", a.decoy_used ? "decoy" : "");
                        li.append(el("span", "term-clue-meta", "R" + round.turn + " · " + tierName(a.tier) + (a.decoy_used ? " · おとり" : "")),
                            el("span", "term-clue-text", a.clue));
                        c.clues.append(li);
                    }
                }
                if (!c.clues.children.length) c.clues.append(el("li", "term-empty", "まだありません"));
                c.log.setPending(view.status.phase === "resolving" ? "[...] 門番AIが応答を解析しています…" : "");
            });
        });
    }

    if (isSpectator) setupSpectator();
    else if (document.getElementById("game-panel")) setupPlayer();
})();
