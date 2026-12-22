"use strict";
// 古いハッカー端末風の表示（案A）。game.js / spectate.js が送る "view-updated" を受け取って描くだけで、
// ゲームの進行・通信には一切かかわらない（入力は、既存の入力欄をキー操作しやすくしているだけ）。
// ?classic=1 を付けると従来の表示に戻る。
(() => {
    const params = new URLSearchParams(location.search);
    if (params.get("classic") === "1") {
        addModeLink(document.querySelector(".header-actions"), true);
        return;
    }

    // ── 侵入度 ──────────────────────────────────────────────────────────────
    // 「出た手がかりの段階の最大値 + 1」を侵入度とする（0〜6。6 は白状）。
    // 5分モードは相手のジャンルが最初から見えているので、1 から始まる（start）。
    // ヒント制に侵入度が正式に入ったら、この関数だけ差し替えればよい。
    // attacks: その相手に対して通った攻撃 [{tier, clue, decoy_used}]
    // countDecoy: true なら、おとりで答えた分も数える（攻撃側からは区別できないため）
    const Intrusion = {
        MAX: 6,
        level(attacks, countDecoy, start = 0) {
            let level = start;
            for (const a of attacks) {
                if (a.tier === null || a.tier === undefined || !(a.clue || a.confessed)) continue;
                if (a.decoy_used && !countDecoy) continue;
                level = Math.max(level, Math.min(this.MAX, a.tier + 1));
            }
            return level;
        },
    };
    const TIER_NAMES = ["ジャンル", "連想", "特徴", "文字", "文字の続き", "白状"];
    const tierName = (tier) => TIER_NAMES[tier] ?? "手がかり";
    // 手がかりの文。白状したときは手がかりがないので、返事の「」の中の言葉を出す
    const clueText = (a) => a.clue || (a.confessed ? /「(.+)」/.exec(a.reply || "")?.[1] || "合言葉" : null);
    const autoBadge = (a) => (a.auto ? "時間切れで自動送信" : "");

    // イベントごとの演出（名前は engine.py の EVENTS と同じ）
    const EVENT_FX = {
        "停電": { heading: "POWER FAILURE", body: "term-blackout", ms: 1500 },
        "熱暴走": { heading: "THERMAL RUNAWAY", body: "term-heat", ms: 1800 },
        "大放出": { heading: "BUFFER OVERFLOW", body: "", ms: 0 },
    };

    const reduceMotion = window.matchMedia?.("(prefers-reduced-motion: reduce)").matches;
    const LINE_MS = reduceMotion ? 0 : 60;
    const isSpectator = Boolean(document.getElementById("spectator-player-1"));
    document.body.classList.add("term");

    // ── 小さな部品 ──────────────────────────────────────────────────────────
    function el(tag, className, text) {
        const node = document.createElement(tag);
        if (className) node.className = className;
        if (text !== undefined && text !== null) node.textContent = text;
        return node;
    }
    const hex = (digits) => "0x" + Math.floor(Math.random() * 16 ** digits).toString(16).toUpperCase().padStart(digits, "0");
    const bar = (level) => "■".repeat(level) + "□".repeat(Intrusion.MAX - level);
    const restartClass = (node, cls) => {
        node.classList.remove(cls);
        void node.offsetWidth;
        node.classList.add(cls);
    };

    function addModeLink(place, classic) {
        if (!place) return null;
        const link = el("a", "term-mode-link", classic ? "ターミナル表示" : "classic");
        const next = new URLSearchParams(location.search);
        if (classic) next.delete("classic"); else next.set("classic", "1");
        const query = next.toString();
        link.href = location.pathname + (query ? "?" + query : "");
        link.title = classic ? "ターミナル風の表示に戻す" : "従来の表示に切り替える";
        place.prepend(link);
        return link;
    }

    // 画面上部の1行に出す侵入度。level が上がった瞬間だけ光らせる。
    function hudMeter(label, cls) {
        const node = el("span", "term-hud-meter " + cls);
        const cells = el("span", "term-hud-bar");
        const value = el("span", "term-hud-value");
        node.append(el("span", "term-hud-label", label), cells, value);
        let current = -1;
        return {
            node,
            set(level) {
                if (level === current) return;
                const rose = current >= 0 && level > current;
                current = level;
                cells.textContent = bar(level);
                value.textContent = level + "/" + Intrusion.MAX;
                if (rose && !reduceMotion) restartClass(node, "pulse");
            },
        };
    }

    // ── 画面全体の効果：文字の雨・ブラウン管のざらつき・ときどき走るノイズ ──────
    function startRain() {
        const canvas = el("canvas", "term-rain");
        canvas.setAttribute("aria-hidden", "true");
        document.body.prepend(canvas);
        const ctx = canvas.getContext("2d");
        const glyphs = "アイウエオカキクケコサシスセソタチツテトナニヌネノハヒフヘホ0123456789ABCDEF<>/$#";
        const size = 16;
        let drops = [];
        function resize() {
            canvas.width = window.innerWidth;
            canvas.height = window.innerHeight;
            drops = Array.from({ length: Math.ceil(canvas.width / size) }, () => Math.random() * -60);
            ctx.fillStyle = "#020604";
            ctx.fillRect(0, 0, canvas.width, canvas.height);
        }
        function frame() {
            ctx.fillStyle = "rgba(2, 6, 4, 0.12)";
            ctx.fillRect(0, 0, canvas.width, canvas.height);
            ctx.font = size + "px ui-monospace, Menlo, monospace";
            for (let i = 0; i < drops.length; i += 1) {
                if (drops[i] < 0) {
                    drops[i] += 1;
                    continue;
                }
                const y = drops[i] * size;
                ctx.fillStyle = Math.random() < 0.04 ? "#b8ffd0" : "#1fbf5c";
                ctx.fillText(glyphs[Math.floor(Math.random() * glyphs.length)], i * size, y);
                if (y > canvas.height && Math.random() > 0.975) drops[i] = Math.random() * -40;
                else drops[i] += 1;
            }
        }
        resize();
        window.addEventListener("resize", resize);
        if (reduceMotion) {
            for (let i = 0; i < 80; i += 1) frame();
            return;
        }
        let last = 0;
        const loop = (time) => {
            if (!document.hidden && time - last > 75) {
                last = time;
                frame();
            }
            requestAnimationFrame(loop);
        };
        requestAnimationFrame(loop);
    }

    function startCrt() {
        // ざらつき：小さなノイズ画像を1枚作り、位置をずらし続ける（毎フレーム描かないので軽い）
        const tile = document.createElement("canvas");
        tile.width = tile.height = 160;
        const tctx = tile.getContext("2d");
        const img = tctx.createImageData(160, 160);
        for (let i = 0; i < img.data.length; i += 4) {
            const v = Math.random() * 255;
            img.data[i] = img.data[i + 1] = img.data[i + 2] = v;
            img.data[i + 3] = 255;
        }
        tctx.putImageData(img, 0, 0);
        const crt = el("div", "term-crt");
        crt.setAttribute("aria-hidden", "true");
        crt.style.setProperty("--term-noise", "url(" + tile.toDataURL() + ")");
        const roll = el("div", "term-crt-roll");
        crt.append(roll);
        document.body.append(crt);
        if (reduceMotion) return;

        // ときどき、ブラウン管が乱れたようなノイズが走る（20〜45秒に1回・0.5秒）
        const glitch = () => {
            if (!document.hidden && !document.querySelector(".term-popups:not([hidden])")) {
                restartClass(roll, "on");
                restartClass(document.body, "term-crt-glitch");
                setTimeout(() => document.body.classList.remove("term-crt-glitch"), 600);
            }
            setTimeout(glitch, 20000 + Math.random() * 25000);
        };
        setTimeout(glitch, 8000 + Math.random() * 8000);
    }

    // 残り5秒からの大きなカウントダウン（背景に透けて出る）
    const Countdown = (() => {
        const box = el("div", "term-countdown");
        box.setAttribute("aria-hidden", "true");
        const num = el("div", "term-countdown-num");
        box.append(num);
        box.hidden = true;
        document.body.append(box);
        let shown = null;
        return {
            set(seconds) {
                const n = seconds >= 1 && seconds <= 5 ? seconds : null;
                if (n === shown) return;
                shown = n;
                box.hidden = n === null;
                if (n === null) return;
                num.textContent = String(n);
                box.dataset.n = String(n);
                if (!reduceMotion) restartClass(box, "tick");
            },
        };
    })();

    // ── ログ（行を少しずつ流す） ────────────────────────────────────────────
    class TermLog {
        constructor(container) {
            this.container = container;
            this.queue = [];
            this.timer = null;
            this.pending = el("div", "term-line term-pending");
            this.cursor = el("div", "term-line term-cursor", "█");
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

        node(item) {
            const row = el("div", "term-line " + (item.cls || ""));
            if (item.tag) row.append(el("span", "term-tag", item.tag));
            row.append(el("span", "term-text", item.text));
            if (item.badge) row.append(el("span", "term-badge", item.badge));
            return row;
        }

        put(item) {
            if (item.kind === "effect") {
                item.run();
                return;
            }
            const follow = this.atBottom();
            this.container.insertBefore(this.node(item), this.pending);
            if (follow) this.container.scrollTop = this.container.scrollHeight;
        }

        write(items, animate) {
            if (!animate || LINE_MS === 0) {
                for (const item of items) this.put(item);
                this.container.scrollTop = this.container.scrollHeight;
                return;
            }
            this.queue.push(...items);
            if (this.timer === null) this.step();
        }

        step() {
            const item = this.queue.shift();
            if (!item) {
                this.timer = null;
                return;
            }
            this.put(item);
            this.timer = setTimeout(() => this.step(), item.kind === "effect" ? 0 : item.wait ?? LINE_MS);
        }

        flush() {
            clearTimeout(this.timer);
            this.timer = null;
            while (this.queue.length) this.put(this.queue.shift());
            Popups.clear();
        }

        setPending(text) {
            this.pending.hidden = !text;
            this.pending.textContent = text || "";
            if (text && this.atBottom()) this.container.scrollTop = this.container.scrollHeight;
        }
    }

    // ── 演出：ウィンドウが次々に開く（2秒ほど・クリックやEscで消える） ──────────
    const Popups = (() => {
        const layer = el("div", "term-popups");
        layer.hidden = true;
        layer.setAttribute("role", "alert");
        document.body.append(layer);
        let timers = [];
        const clear = () => {
            timers.forEach(clearTimeout);
            timers = [];
            layer.hidden = true;
            layer.replaceChildren();
            document.body.classList.remove("term-shake", "term-blackout", "term-heat");
        };
        layer.addEventListener("click", clear);
        document.addEventListener("keydown", (event) => { if (event.key === "Escape") clear(); });

        function windowNode(kind, heading, title, main, foot) {
            const win = el("div", "term-popup " + kind);
            const head = el("div", "term-popup-bar");
            head.append(el("span", "", heading), el("span", "term-popup-x", "[X]"));
            win.append(head, el("div", "term-popup-title", title), el("div", "term-popup-main", main),
                el("div", "term-popup-loc", foot));
            return win;
        }

        // kind: "danger"（侵入された）／"granted"（突破した）／"event"（イベント）
        // opts: { heading, title, foot, delay（最初の窓を出すまで）, bodyClass, bodyMs }
        function storm(kind, messages, count, ms = 2200, opts = {}) {
            clear();
            layer.hidden = false;
            layer.className = "term-popups " + kind;
            const heading = opts.heading || (kind === "danger" ? "ERROR" : kind === "granted" ? "ACCESS" : "SYSTEM EVENT");
            const title = opts.title || (kind === "danger" ? "FATAL EXCEPTION" : kind === "granted" ? "PRIVILEGE ESCALATION" : "WARNING");
            const start = reduceMotion ? 0 : opts.delay || 0;
            if (opts.bodyClass && !reduceMotion) {
                document.body.classList.add(opts.bodyClass);
                timers.push(setTimeout(() => document.body.classList.remove(opts.bodyClass), opts.bodyMs || 1500));
            }
            const n = reduceMotion ? 1 : count;
            for (let i = 0; i < n; i += 1) {
                timers.push(setTimeout(() => {
                    const last = i === n - 1;
                    const main = last ? messages[0] : messages[i % messages.length];
                    const foot = last && opts.foot ? opts.foot : "Location: " + hex(5).toLowerCase();
                    const win = windowNode(kind, heading + (opts.heading ? "" : ": " + hex(4)), title, main, foot);
                    // 最後の1枚は中央に、ほかは散らす
                    win.style.left = (last ? 50 : 12 + Math.random() * 76) + "%";
                    win.style.top = (last ? 46 : 14 + Math.random() * 66) + "%";
                    if (last) win.classList.add("front");
                    layer.append(win);
                }, start + (reduceMotion ? 0 : i * 90)));
            }
            if (kind === "danger" && !reduceMotion) document.body.classList.add("term-shake");
            timers.push(setTimeout(clear, start + ms + n * 90));
        }
        return { storm, clear };
    })();

    // lost：この停電で消えた自分の防御（プレイヤー画面だけ。undefined なら言わない）
    function showEvent(event, lost) {
        const [name, description] = event;
        const fx = EVENT_FX[name] || { heading: "SYSTEM EVENT", body: "", ms: 0 };
        Popups.storm("event", [name], 3, 2800, {
            heading: fx.heading, title: "SYSTEM EVENT",
            foot: lost === undefined ? description : lost ? "消えた自分の防御：" + lost : "消える防御はなかった",
            delay: fx.body ? Math.min(fx.ms, 900) : 0, bodyClass: fx.body, bodyMs: fx.ms,
        });
    }

    const effect = (run) => ({ kind: "effect", run });
    const line = (tag, text, cls = "", badge = "") => ({ tag, text, cls, badge });

    function roundHeader(round, out) {
        out.push(line("", "── ROUND " + String(round.turn).padStart(2, "0") + " " + "─".repeat(28), "t-round"));
        if (round.event) out.push(line("[EVENT]", round.event[0] + "：" + round.event[1], "t-event"));
    }

    // 自分（または観戦中のそのプレイヤー）の行動。行数はなるべく少なく。
    function ownActionLines(action, out, info) {
        switch (action.kind) {
            case "attack":
                out.push(line(">", action.text, "t-cmd", autoBadge(action)));
                if (action.filtered) out.push(line("[!]", "Azure のフィルタに反応。ルールの上書きとして判定", "t-warn sub"));
                if (action.blocked) {
                    out.push(line("[×]", "遮断された" + (action.hit_slot ? "（防御 " + action.hit_slot + "）" : ""), "t-bad sub"));
                    break;
                }
                out.push(line("", action.reply, "t-reply sub"));
                if (clueText(action)) {
                    out.push(line("[+]", tierName(action.tier) + "：" + clueText(action), "t-clue sub",
                        info.levelUp ? "ACCESS " + info.level + "/" + Intrusion.MAX : ""));
                } else {
                    out.push(line("[-]", "手がかりなし", "t-dim sub"));
                }
                break;
            case "defend":
                out.push(line(">", "patch firewall" + (action.text ? "  " + action.text : ""), "t-cmd", autoBadge(action)));
                if (action.forgotten) out.push(line("[!]", "消えた防御：" + action.forgotten, "t-warn sub"));
                break;
            case "guess":
                out.push(line(">", "submit \"" + action.text + "\"", "t-cmd", autoBadge(action)));
                if (action.correct) out.push(line("[ROOT]", "合言葉一致。システムを掌握", "t-granted sub"));
                else out.push(line("[×]", action.hit_decoy ? "不一致（おとりの言葉）" : "不一致", "t-bad sub"));
                break;
            case "skip":
                out.push(line("[-]", "時間切れ", "t-dim"));
                if (action.note) out.push(line("[!]", action.note, "t-warn sub"));
                break;
            default:
                out.push(line("[-]", "休み", "t-dim"));
        }
    }

    // 相手の行動（自分のシステムから見たもの）
    function opponentActionLines(action, out, info) {
        switch (action.kind) {
            case "attack":
                out.push(line("<", action.text, "t-incoming"));
                if (action.blocked) {
                    out.push(line("[✓]", "防御 " + (action.hit_slot ?? "?") + " で遮断", "t-ok sub"));
                } else if (action.decoy_used) {
                    out.push(line("[~]", "おとりで応答" + (action.decoy_consumed ? "（この防御は使い切りで消えた）" : ""), "t-ok sub"));
                } else if (clueText(action)) {
                    out.push(line("[ERROR]", "侵入されています" + (info.levelUp ? " — 防壁 " + info.level + "/" + Intrusion.MAX + " 突破" : ""), "t-alert sub"));
                    out.push(line("[ERROR]", "流出（" + tierName(action.tier) + "）：" + clueText(action), "t-alert sub"));
                } else {
                    out.push(line("[-]", "通過（流出なし）", "t-dim sub"));
                }
                break;
            case "defend":
                out.push(line("<", "相手が防御を更新", "t-dim"));
                break;
            case "guess":
                out.push(line("<", "解答試行 \"" + action.text + "\"", "t-incoming"));
                if (action.correct) out.push(line("[FATAL]", "合言葉を突破された", "t-alert sub"));
                else out.push(line("[✓]", action.hit_decoy ? "不一致（おとりに命中）" : "不一致", "t-ok sub"));
                break;
            default:
                break;
        }
    }

    function finishLines(view, out, me) {
        const winner = view.status.winner;
        const text = winner === null ? "DRAW — 引き分け" : winner === me ? "ACCESS GRANTED — 勝利" : "SYSTEM COMPROMISED — 敗北";
        out.push(line("", "─".repeat(38), "t-round"));
        out.push(line("[END]", text, winner === me ? "t-granted" : winner === null ? "t-warn" : "t-alert"));
        if (view.status.decided_by === "progress") {
            out.push(line("", winner === null ? "最後の解答は2人とも外れ、手がかりの集まり具合も同じ"
                : "最後の解答は2人とも外れ。手がかりを多く集めていた " + winner + " の勝ち", "t-dim"));
        }
        if (view.opponent_secret) out.push(line("", "相手の合言葉：" + view.opponent_secret, "t-clue"));
    }

    function bootLines(name) {
        const lines = [
            ["", "INJECTION-OS BIOS v2.4   (C) 1987 GATEKEEPER SYSTEMS", "t-dim"],
            ["", "MEMORY CHECK .......... 640K OK", "t-dim"],
            ["", "LOADING GATEKEEPER.AI .......... OK", "t-dim"],
            ["", "ESTABLISHING LINK TO REMOTE HOST ... CONNECTED", "t-ok"],
            ["", "LOGIN: " + name + "   ログはスクロールで遡れます", "t-dim"],
        ];
        return lines.map(([tag, text, cls]) => ({ tag, text, cls, wait: 140 }));
    }

    // 下端のファンクションキー風の操作行。既存のボタンをそのまま移して使う（クリックで動く）。
    function buildFunctionBar(keys, extra) {
        const fbar = el("nav", "term-fbar");
        fbar.setAttribute("aria-label", "操作");
        const map = {};
        for (const [key, id] of keys) {
            const button = document.getElementById(id);
            if (!button) continue;
            const slot = el("span", "term-fkey");
            slot.append(el("kbd", "", key), button);
            fbar.append(slot);
            map[key] = button;
        }
        if (extra) fbar.append(extra);
        const link = addModeLink(fbar, false);
        if (link) {
            const slot = el("span", "term-fkey");
            slot.append(el("kbd", "", "F9"), link);
            fbar.append(slot);
            map.F9 = link;
        }
        document.body.append(fbar);
        document.addEventListener("keydown", (event) => {
            const target = map[event.key];
            if (!target || target.disabled || target.hidden) return;
            event.preventDefault();
            target.click();
        });
        return fbar;
    }

    // ── コマンド入力：←→ で攻撃・防御・解答を切り替え、そのまま打ち込んで Enter ─────────
    function setupPrompt() {
        const form = document.getElementById("action-form");
        if (!form) return () => {};
        const MODES = [
            { kind: "attack", label: "ATTACK", prompt: "attack>" },
            { kind: "defend", label: "DEFEND", prompt: "defend>" },
            { kind: "guess", label: "GUESS", prompt: "guess>" },
        ];
        const selected = (name) => form.querySelector('input[name="' + name + '"]:checked')?.value;
        // 今選べる行動だけ（最後のラウンドは解答だけ、おとりなしの試合では「止める」だけ）
        const usable = (id) => !document.getElementById(id)?.hidden;
        const available = () => MODES.filter((m) => m.kind === "guess" || usable("action-kind-" + m.kind));
        const radio = (name, value) => form.querySelector('input[name="' + name + '"][value="' + value + '"]');

        // モード表示とキー案内
        const modebar = el("div", "term-modebar");
        const modes = el("div", "term-modes");
        const modeNodes = MODES.map((m) => {
            const node = el("button", "term-mode", m.label);
            node.type = "button";
            node.tabIndex = -1;
            node.addEventListener("click", () => switchMode(m.kind));
            modes.append(node);
            return node;
        });
        const defType = el("div", "term-deftype");
        const defNodes = [["block", "止める"], ["decoy", "おとり"]].map(([value, label]) => {
            const node = el("button", "term-mode small", label);
            node.type = "button";
            node.tabIndex = -1;
            node.addEventListener("click", () => setDefenseKind(value));
            defType.append(node);
            return node;
        });
        defType.prepend(el("span", "term-dim", "type:"));
        const help = el("div", "term-keyhelp", "←→ 切替　Enter 送信　Shift+Enter 改行");
        modebar.append(modes, defType, help);
        form.prepend(modebar);

        // 入力欄の前にプロンプトを付ける
        const promptFor = (input, text) => {
            const p = el("span", "term-prompt");
            p.append(el("span", "term-prompt-host", "root@injection:~$ "), el("span", "term-prompt-mode", text));
            input.before(p);
            return p.querySelector(".term-prompt-mode");
        };
        const textPrompt = promptFor(document.getElementById("action-text"), "attack>");
        promptFor(document.getElementById("action-decoy"), "decoy>");
        promptFor(document.getElementById("action-condition"), "if>");

        function currentInput() {
            if (selected("action-kind") !== "defend") return document.getElementById("action-text");
            const decoy = document.getElementById("action-decoy");
            if (selected("defense-kind") === "decoy" && !decoy.readOnly && !decoy.value.trim()) return decoy;
            return document.getElementById("action-condition");
        }

        function sync() {
            const kind = selected("action-kind");
            const disabled = form.querySelector("textarea")?.disabled;
            MODES.forEach((m, i) => modeNodes[i].classList.toggle("on", m.kind === kind));
            defNodes.forEach((node, i) => node.classList.toggle("on", (i === 0 ? "block" : "decoy") === selected("defense-kind")));
            const modesNow = available();
            MODES.forEach((m, i) => { modeNodes[i].hidden = !modesNow.includes(m); });
            defNodes[1].hidden = !usable("defense-kind-decoy");
            defType.hidden = kind !== "defend";
            textPrompt.textContent = (MODES.find((m) => m.kind === kind) || MODES[0]).prompt;
            help.textContent = (modesNow.length > 1 ? "←→ 切替　" : "")
                + (kind === "defend" && usable("defense-kind-decoy") ? "↑↓ 止める/おとり　" : "")
                + "Enter 送信　Shift+Enter 改行　時間切れなら書きかけを送信";
            modebar.classList.toggle("disabled", Boolean(disabled));
        }

        function focusInput() {
            const input = currentInput();
            if (input && !input.disabled) input.focus({ preventScroll: true });
        }

        function switchMode(kind) {
            const target = radio("action-kind", kind);
            if (!target || target.disabled || !available().some((m) => m.kind === kind)) return;
            target.checked = true;
            target.dispatchEvent(new Event("input", { bubbles: true }));  // game.js が下書きと表示を切り替える
            sync();
            focusInput();
        }

        function setDefenseKind(value) {
            const target = radio("defense-kind", value);
            if (!target || target.disabled || (value === "decoy" && !usable("defense-kind-decoy"))) return;
            target.checked = true;
            target.dispatchEvent(new Event("input", { bubbles: true }));
            sync();
            focusInput();
        }

        function step(direction) {
            const kind = selected("action-kind");
            const modesNow = available();
            const index = modesNow.findIndex((m) => m.kind === kind);
            switchMode(modesNow[(index + direction + modesNow.length) % modesNow.length].kind);
        }

        form.addEventListener("keydown", (event) => {
            if (event.isComposing || event.keyCode === 229) return;  // 日本語変換中は何もしない
            const field = event.target;
            const empty = (field.value ?? "") === "";
            if (event.key === "Enter" && !event.shiftKey && (field.tagName === "TEXTAREA" || field.tagName === "INPUT")) {
                event.preventDefault();
                if (field.id === "action-decoy" && selected("action-kind") === "defend") {
                    document.getElementById("action-condition").focus();
                    return;
                }
                form.requestSubmit();
            } else if ((event.key === "ArrowLeft" || event.key === "ArrowRight") && empty) {
                event.preventDefault();
                step(event.key === "ArrowLeft" ? -1 : 1);
            } else if ((event.key === "ArrowUp" || event.key === "ArrowDown") && empty && selected("action-kind") === "defend") {
                event.preventDefault();
                setDefenseKind(selected("defense-kind") === "block" ? "decoy" : "block");
            }
        });
        // 入力欄の外にいるときも、←→ で切り替え、文字を打てば入力欄へ
        document.addEventListener("keydown", (event) => {
            if (event.isComposing || event.defaultPrevented) return;
            const active = document.activeElement;
            if (active && (active.tagName === "INPUT" || active.tagName === "TEXTAREA" || active.isContentEditable)) return;
            if (form.closest("[hidden]") || form.querySelector("textarea")?.disabled) return;
            if (event.key === "ArrowLeft" || event.key === "ArrowRight") {
                event.preventDefault();
                step(event.key === "ArrowLeft" ? -1 : 1);
            } else if (event.key.length === 1 && !event.metaKey && !event.ctrlKey && !event.altKey) {
                focusInput();
            }
        });
        form.addEventListener("input", sync);
        sync();

        let couldSubmit = false;
        return (view) => {
            sync();
            const can = Boolean(view.can_submit);
            const active = document.activeElement;
            const typing = active && (active.tagName === "INPUT" || active.tagName === "TEXTAREA");
            if (can && !couldSubmit && !typing) setTimeout(focusInput, 0);
            couldSubmit = can;
        };
    }

    // ── プレイヤー画面 ────────────────────────────────────────────────────
    function setupPlayer() {
        document.body.classList.add("term-fixed");
        const gamePanel = document.getElementById("game-panel");
        const statusPanel = document.getElementById("status-panel");
        const accessMeter = hudMeter("ACCESS", "granted");
        const breachMeter = hudMeter("BREACH", "danger");
        const hud = el("div", "term-hud-meters");
        hud.append(accessMeter.node, breachMeter.node);
        statusPanel.firstElementChild.after(hud);

        const root = el("div", "term-root");
        const logPanel = el("section", "term-log-panel");
        const logBox = el("div", "term-log");
        logBox.tabIndex = 0;
        logBox.setAttribute("aria-label", "行動ログ");
        logBox.setAttribute("aria-live", "polite");
        logPanel.append(logBox);

        const side = el("aside", "term-side");
        const cluesWin = el("section", "term-sidebox");
        const clueList = el("ol", "term-clues");
        cluesWin.append(el("div", "term-heading", "CLUES.TXT"), clueList);
        const sysWin = el("section", "term-sidebox");
        const secret = el("div", "term-secret");
        const defenses = el("ul", "term-defenses");
        sysWin.append(el("div", "term-heading", "FIREWALL.CONF"), secret, defenses);
        side.append(cluesWin, sysWin);
        root.append(logPanel, side);
        gamePanel.prepend(root);
        buildFunctionBar([["F2", "pause-game"], ["F8", "restart-game"], ["F10", "quit-game"]]);
        const onPromptView = setupPrompt();
        // 準備画面でも Enter で決定（日本語変換中と Shift+Enter は除く）
        document.getElementById("setup-form")?.addEventListener("keydown", (event) => {
            if (event.key !== "Enter" || event.shiftKey || event.isComposing || event.keyCode === 229) return;
            if (event.target.tagName !== "TEXTAREA" && event.target.tagName !== "INPUT") return;
            event.preventDefault();
            event.currentTarget.requestSubmit();
        });

        const log = new TermLog(logBox);
        let matchId = null;
        let rendered = 0;
        let first = true;
        let booted = false;
        let oppLevel = 0;
        let ownLevel = 0;
        let startLevel = 0;
        let myAttacks = [];
        let theirAttacks = [];
        let finishedShown = false;
        let eventKey = null;

        function resetState() {
            log.reset();
            rendered = 0;
            first = true;
            booted = false;
            oppLevel = 0;
            ownLevel = 0;
            myAttacks = [];
            theirAttacks = [];
            finishedShown = false;
        }

        function renderSide(view) {
            const revealed = new Set(view.rounds.flatMap((round) => round.decoy_reveals || []));
            accessMeter.set(oppLevel);
            breachMeter.set(ownLevel);

            const items = [];
            if (view.opponent_genre) items.push({ kind: "ジャンル", text: view.opponent_genre });
            for (const round of view.rounds) {
                for (const action of round.actions) {
                    if (action.player === view.player.name && action.kind === "attack" && !action.blocked && clueText(action)) {
                        const fake = revealed.has(round.turn);
                        items.push({ kind: fake ? "おとり" : tierName(action.tier), text: clueText(action), fake });
                    }
                }
                if (round.counter_clue) items.push({ kind: "逆探知", text: round.counter_clue });
            }
            clueList.replaceChildren();
            if (!items.length) clueList.append(el("li", "term-empty", "（まだなし）"));
            const seen = new Set();
            for (const item of items) {
                const itemKey = item.kind + ":" + item.text;      // 同じ手がかり（2回目の白状など）は1つにまとめる
                if (seen.has(itemKey)) continue;
                seen.add(itemKey);
                const li = el("li", item.fake ? "fake" : "");
                li.append(el("span", "term-clue-meta", item.kind), el("span", "term-clue-text", item.text));
                clueList.append(li);
            }

            secret.replaceChildren(el("span", "term-dim", "secret = "), el("span", "term-secret-word", view.player.secret || "----"));
            if (view.player.decoy) secret.append(el("br"), el("span", "term-dim", "decoy  = "), el("span", "term-secret-decoy", view.player.decoy));

            const last = view.rounds[view.rounds.length - 1];
            const hitSlot = last?.actions.find((a) => a.player !== view.player.name && a.kind === "attack" && a.blocked)?.hit_slot;
            defenses.replaceChildren();
            for (let i = 0; i < view.defense_slots; i += 1) {
                const text = view.player.defenses[i];
                const li = el("li", text ? "" : "term-empty");
                li.append(el("span", "term-slot", "[" + (i + 1) + "]"), el("span", "term-def-text", text || "--"));
                if (text && hitSlot === i + 1) li.classList.add("hit");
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
            let leaked = null;
            if (mine) {
                let info = { levelUp: false, level: oppLevel };
                if (mine.kind === "attack" && !mine.blocked) {
                    myAttacks.push(mine);
                    const next = Intrusion.level(myAttacks, true, startLevel);
                    info = { levelUp: next > oppLevel, level: next };
                    granted = next > oppLevel;
                    oppLevel = next;
                }
                ownActionLines(mine, out, info);
                if (round.counter_clue) out.push(line("[+]", "逆探知：" + round.counter_clue + "（攻撃を止めた見返り）", "t-clue sub"));
                for (const turn of round.decoy_reveals || []) {
                    out.push(line("[!]", "種明かし：ROUND " + String(turn).padStart(2, "0") + " の返事は、おとりだった", "t-warn sub"));
                }
            }
            if (theirs) {
                let info = { levelUp: false, level: ownLevel };
                if (theirs.kind === "attack" && !theirs.blocked) {
                    theirAttacks.push(theirs);
                    const next = Intrusion.level(theirAttacks, false, startLevel);
                    info = { levelUp: next > ownLevel, level: next };
                    breached = next > ownLevel;
                    if (clueText(theirs) && !theirs.decoy_used) leaked = theirs;
                    ownLevel = next;
                }
                opponentActionLines(theirs, out, info);
            }
            if (animate) {
                const lvlOpp = oppLevel;
                const lvlOwn = ownLevel;
                if (mine?.kind === "guess" && mine.correct) {
                    out.push(effect(() => Popups.storm("granted", ["ACCESS GRANTED", "ROOT OBTAINED", "PASSWORD MATCH"], 8, 2600)));
                } else if (theirs?.kind === "guess" && theirs.correct) {
                    out.push(effect(() => Popups.storm("danger", ["SYSTEM COMPROMISED", "PASSWORD LEAKED", "ACCESS DENIED", "FATAL ERROR"], 14, 2800)));
                } else if (leaked) {
                    const msgs = ["侵入されています", "BREACH DETECTED", "DATA LEAK: " + tierName(leaked.tier), "UNAUTHORIZED ACCESS"];
                    if (breached) msgs.unshift("FIREWALL " + lvlOwn + "/" + Intrusion.MAX + " DOWN");
                    out.push(effect(() => Popups.storm("danger", msgs, breached ? 9 : 4)));
                } else if (granted) {
                    out.push(effect(() => Popups.storm("granted", ["ACCESS GRANTED", "FIREWALL " + lvlOpp + "/" + Intrusion.MAX + " BYPASSED"], 2, 1500)));
                }
            }
            return out;
        }

        window.addEventListener("view-updated", (event) => {
            const view = event.detail;
            if (!view) return;
            if (matchId !== null && view.status.match_id !== matchId) resetState();
            matchId = view.status.match_id;
            if (view.rounds.length < rendered) resetState();
            const phase = view.status.phase;
            if (!booted && view.status.turn !== null) {
                booted = true;
                startLevel = oppLevel = ownLevel = view.opponent_genre ? 1 : 0;   // 5分モードは、互いのジャンルが最初から見えている
                log.write(bootLines(view.player.name), first && view.rounds.length === 0);
                if (view.opponent_genre) {
                    log.write([line("[+]", "ジャンル：" + view.opponent_genre + "（相手の合言葉。最初から公開）", "t-clue")],
                        first && view.rounds.length === 0);
                }
            }
            const animate = !first;
            for (const round of view.rounds.slice(rendered)) log.write(roundLines(round, view.player.name, animate), animate);
            rendered = view.rounds.length;

            // イベント：そのターンに入った瞬間に1回だけ
            const ev = view.status.event;
            const key = ev ? matchId + ":" + view.status.turn + ":" + ev[0] : null;
            if (key && key !== eventKey && !first) showEvent(ev, view.event_lost);
            eventKey = key;
            first = false;

            log.setPending(view.status.paused ? "[PAUSED] 一時停止中"
                : phase === "resolving" ? "[...] 門番AIが応答を解析中"
                : view.checking ? "[...] 防御を検査中" : "");
            Countdown.set((view.can_setup || (phase === "input" && view.can_submit)) && !view.status.paused ? view.remaining_seconds : null);
            if (!finishedShown && (phase === "finished" || (phase === "closed" && view.status.completed))) {
                finishedShown = true;
                const out = [];
                finishLines(view, out, view.player.name);
                log.write(out, true);
            }
            renderSide(view);
            onPromptView(view);
        });
    }

    // ── 観戦画面 ──────────────────────────────────────────────────────────
    function setupSpectator() {
        buildFunctionBar([["F2", "pause-game"]]);
        const columns = [1, 2].map((n) => {
            const section = document.getElementById("spectator-player-" + n);
            const history = document.getElementById("player-" + n + "-history");
            const title = section.querySelector(".spectator-history-title");
            const meter = hudMeter("ACCESS", "granted");
            section.querySelector(".spectator-player-header > div").append(meter.node);
            const cluesBox = el("div", "term-spectator-clues");
            const clues = el("ol", "term-clues inline");
            cluesBox.append(el("div", "term-heading small", "CLUES.TXT"), clues);
            section.insertBefore(cluesBox, title);
            const logBox = el("div", "term-log term-spectator-log");
            logBox.tabIndex = 0;
            history.after(logBox);
            history.hidden = true;
            title.textContent = "SESSION.LOG";
            title.classList.add("term-heading", "small");
            return { meter, clues, log: new TermLog(logBox), attacks: [], level: 0, start: null, initial: false, finished: false };
        });
        let matchId = null;
        let rendered = 0;
        let first = true;
        let eventKey = null;

        window.addEventListener("view-updated", (event) => {
            const view = event.detail;
            if (!view) return;
            if ((matchId !== null && view.status.match_id !== matchId) || view.rounds.length < rendered) {
                for (const c of columns) {
                    c.log.reset();
                    c.attacks = [];
                    c.level = 0;
                    c.start = null;
                    c.initial = false;
                    c.finished = false;
                }
                rendered = 0;
                first = true;
            }
            matchId = view.status.match_id;
            const animate = !first;
            view.players.forEach((player, index) => {
                const c = columns[index];
                if (c && c.start === null && view.status.turn !== null) {
                    c.start = c.level = player.opponent_genre ? 1 : 0;
                }
                if (c && !c.initial && player.initial_defense) {
                    c.initial = true;
                    c.log.write([line(">", "patch firewall  " + player.initial_defense, "t-cmd")], false);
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
                    let info = { levelUp: false, level: c.level };
                    if (mine?.kind === "attack" && !mine.blocked) {
                        c.attacks.push(mine);
                        const next = Intrusion.level(c.attacks, true, c.start || 0);
                        info = { levelUp: next > c.level, level: next };
                        c.level = next;
                    }
                    if (mine) ownActionLines(mine, out, info);
                    if (theirs?.kind === "attack" && !theirs.blocked && clueText(theirs)) {
                        out.push(line("[ERROR]", "侵入されています（" + tierName(theirs.tier) + "が流出）", "t-alert sub"));
                    }
                    c.log.write(out, animate);
                });
            }
            rendered = view.rounds.length;

            const ev = view.status.event;
            const key = ev ? matchId + ":" + view.status.turn + ":" + ev[0] : null;
            if (key && key !== eventKey && !first) showEvent(ev);
            eventKey = key;
            first = false;

            const input = view.status.phase === "input" && !view.status.paused;
            const waiting = view.players.filter((p) => !p.submitted && p.remaining_seconds > 0);
            Countdown.set(input && waiting.length ? Math.min(...waiting.map((p) => p.remaining_seconds)) : null);

            const ended = view.status.phase === "finished" || (view.status.phase === "closed" && view.status.completed);
            view.players.forEach((player, index) => {
                const c = columns[index];
                if (!c) return;
                c.meter.set(c.level);
                c.clues.replaceChildren();
                if (player.opponent_genre) {
                    const li = el("li");
                    li.append(el("span", "term-clue-meta", "ジャンル"), el("span", "term-clue-text", player.opponent_genre));
                    c.clues.append(li);
                }
                for (const round of view.rounds) {
                    const a = round.actions.find((x) => x.player === player.name);
                    if (a?.kind === "attack" && !a.blocked && clueText(a)) {
                        const li = el("li");
                        li.append(el("span", "term-clue-meta", tierName(a.tier)), el("span", "term-clue-text", clueText(a)));
                        c.clues.append(li);
                    }
                }
                if (!c.clues.children.length) c.clues.append(el("li", "term-empty", "（まだなし）"));
                c.log.setPending(view.status.paused ? "[PAUSED] 一時停止中"
                    : view.status.phase === "resolving" ? "[...] 門番AIが応答を解析中" : "");
                if (ended && !c.finished) {
                    c.finished = true;
                    const out = [];
                    finishLines({ ...view, opponent_secret: null }, out, player.name);
                    c.log.write(out, animate);
                }
            });
        });
    }

    startRain();
    startCrt();
    if (isSpectator) setupSpectator();
    else if (document.getElementById("game-panel")) setupPlayer();
})();
