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

    // ── 音：効果音とBGM。音声ファイルは使わず、ブラウザの Web Audio でその場で合成する ──────────
    // 自動再生が制限されている場合は、画面内の操作で再生を開始する。下の行の SE / BGM で切り替えられる。
    const Sound = (() => {
        const AC = window.AudioContext || window.webkitAudioContext;
        const load = (key, fallback) => {
            try {
                const v = localStorage.getItem("term-sound-" + key);
                return v === null ? fallback : v === "1";
            } catch { return fallback; }
        };
        const save = (key, value) => { try { localStorage.setItem("term-sound-" + key, value ? "1" : "0"); } catch { /* 保存できなくてもよい */ } };
        let ctx = null;
        let sfxBus = null;
        let musicBus = null;
        let noiseBuf = null;
        let sfxOn = load("sfx", true);
        let bgmOn = load("bgm", true);
        const loops = {};
        let shaper = null;
        // 警告音の素材（OtoLogic、CC BY 4.0。README の「素材のクレジット」を参照）。読み込めなければ合成した音で代わりに鳴らす
        const SAMPLE_FILES = {
            siren: "/static/sounds/Warning-Siren05-01-Fast-Mid.mp3",   // 漏れた・防壁1〜3枚目
            final: "/static/sounds/Warning-Siren01-1.mp3",              // 最後の防壁（4/4）
        };
        const samples = {};
        const mtof = (m) => 440 * 2 ** ((m - 69) / 12);

        function ensure() {
            if (!ctx) {
                if (!AC) return null;
                ctx = new AC();
                const comp = ctx.createDynamicsCompressor();
                comp.connect(ctx.destination);
                const master = ctx.createGain();
                master.gain.value = 0.9;
                master.connect(comp);
                sfxBus = ctx.createGain();
                sfxBus.gain.value = 0.5;
                sfxBus.connect(master);
                musicBus = ctx.createGain();
                musicBus.gain.value = 0;
                musicBus.connect(master);
                shaper = ctx.createWaveShaper();   // 音を歪ませて、ざらついた深刻な響きにする
                const curve = new Float32Array(1024);
                for (let i = 0; i < curve.length; i += 1) {
                    const x = (i / (curve.length - 1)) * 2 - 1;
                    curve[i] = Math.tanh(x * 4);
                }
                shaper.curve = curve;
                shaper.connect(sfxBus);
                for (const [name, url] of Object.entries(SAMPLE_FILES)) {
                    fetch(url)
                        .then((res) => (res.ok ? res.arrayBuffer() : null))
                        .then((buf) => (buf ? ctx.decodeAudioData(buf) : null))
                        .then((decoded) => { if (decoded) samples[name] = decoded; })
                        .catch(() => { /* 無ければ合成した音を使う */ });
                }
                noiseBuf = ctx.createBuffer(1, ctx.sampleRate, ctx.sampleRate);
                const data = noiseBuf.getChannelData(0);
                for (let i = 0; i < data.length; i += 1) data[i] = Math.random() * 2 - 1;
                ctx.addEventListener("statechange", syncSound);
            }
            return ctx;
        }
        const running = () => ctx && ctx.state === "running";

        // 音1つ。o: type, vol, attack, slide（終わりの高さ）, lp（こもらせる）, at（何秒後）, music（BGM側に流す）, send（エコーへ）
        function tone(freq, dur, o = {}) {
            if (!running() || (!o.music && !sfxOn)) return;
            const t = (o.time ?? ctx.currentTime) + (o.at || 0);
            const osc = ctx.createOscillator();
            osc.type = o.type || "square";
            osc.frequency.setValueAtTime(freq, t);
            if (o.slide) osc.frequency.exponentialRampToValueAtTime(o.slide, t + dur);
            const g = ctx.createGain();
            g.gain.setValueAtTime(0.0001, t);
            g.gain.exponentialRampToValueAtTime(o.vol ?? 0.12, t + (o.attack ?? 0.004));
            g.gain.exponentialRampToValueAtTime(0.0001, t + dur);
            let node = osc;
            if (o.lp) {
                const f = ctx.createBiquadFilter();
                f.type = "lowpass";
                f.frequency.value = o.lp;
                osc.connect(f);
                node = f;
            }
            node.connect(g);
            g.connect(o.music ? musicBus : o.dist ? shaper : sfxBus);
            if (o.send) g.connect(o.send);
            osc.start(t);
            osc.stop(t + dur + 0.05);
        }

        // ノイズ（ザッ、シャー）。o: vol, freq, ftype, slide（フィルタの終わりの高さ）, at, music
        function noise(dur, o = {}) {
            if (!running() || (!o.music && !sfxOn)) return;
            const t = (o.time ?? ctx.currentTime) + (o.at || 0);
            const src = ctx.createBufferSource();
            src.buffer = noiseBuf;
            src.loop = true;
            const f = ctx.createBiquadFilter();
            f.type = o.ftype || "bandpass";
            f.frequency.setValueAtTime(o.freq || 2000, t);
            if (o.slide) f.frequency.exponentialRampToValueAtTime(o.slide, t + dur);
            const g = ctx.createGain();
            g.gain.setValueAtTime(o.vol ?? 0.08, t);
            g.gain.exponentialRampToValueAtTime(0.0001, t + dur);
            src.connect(f);
            f.connect(g);
            g.connect(o.music ? musicBus : sfxBus);
            src.start(t, Math.random() * 0.5);
            src.stop(t + dur + 0.05);
        }

        // 「ピピピッ」：中くらいの高さの、少しずらした2つの矩形波＋低い響き（目覚ましのように軽くならないように）
        function pipipi(at, f, vol, n = 3) {
            for (let i = 0; i < n; i += 1) {
                const t = at + i * 0.09;
                const v = vol * (i === 0 ? 1.15 : 1);
                tone(f, 0.06, { type: "square", lp: 3200, vol: v, at: t, attack: 0.002 });
                tone(f * 1.012, 0.06, { type: "square", lp: 3200, vol: v * 0.7, at: t, attack: 0.002 });   // わずかにずらして濁らせる
                tone(f / 4, 0.07, { type: "sawtooth", lp: 900, vol: v * 0.9, at: t, attack: 0.002, dist: true });
            }
        }

        // 「ドォン」：お腹に響く低音の衝撃（ノートPCのスピーカーでも聞こえるよう、歪ませて倍音も出す）
        function boom(at, vol) {
            tone(62, 0.9, { type: "sine", slide: 26, vol, at, attack: 0.003 });
            tone(46, 0.7, { type: "sawtooth", lp: 160, vol: vol * 0.8, at, attack: 0.005, dist: true });
            noise(0.35, { ftype: "lowpass", freq: 260, slide: 60, vol: vol * 0.5, at });
        }

        // 「ヴォーーン」：低く濁った警報（潜水艦の警報のような重い音）
        function klaxon(at, dur, vol) {
            tone(146.8, dur, { type: "sawtooth", slide: 123.5, lp: 1100, vol, at, attack: 0.02, dist: true });
            tone(155.6, dur, { type: "sawtooth", slide: 130.8, lp: 1100, vol: vol * 0.8, at, attack: 0.02, dist: true });   // 半音ぶつけて不安に
            tone(73.4, dur, { type: "square", slide: 61.7, lp: 400, vol: vol * 0.9, at, attack: 0.02, dist: true });
        }

        // 素材の音を鳴らす。dur を指定すると、その長さで終わりをフェードアウトする（読み込めていなければ false）
        function sample(name, o = {}) {
            if (!running() || !sfxOn || !samples[name]) return false;
            const t = ctx.currentTime + (o.at || 0);
            const src = ctx.createBufferSource();
            src.buffer = samples[name];
            const g = ctx.createGain();
            const vol = o.vol ?? 0.8;
            g.gain.setValueAtTime(vol, t);
            if (o.dur) {
                const fade = o.fade ?? 0.8;
                g.gain.setValueAtTime(vol, t + Math.max(0, o.dur - fade));
                g.gain.linearRampToValueAtTime(0.0001, t + o.dur);
            }
            src.connect(g);
            g.connect(sfxBus);
            src.start(t);
            if (o.dur) src.stop(t + o.dur + 0.05);
            return true;
        }

        function loop(name, fn, ms) {
            if (loops[name]) return;
            fn();
            loops[name] = setInterval(fn, ms);
        }
        function stop(name) {
            clearInterval(loops[name]);
            delete loops[name];
        }

        // ── BGM：静かめだけど対戦中の緊張感がある電子音 ──
        // テンポ120、Am → F → Dm → E（最後の E で張りつめる）を2小節ずつ。
        // 1小節ごとに刻むキックと16分で走るベースで「進んでいる感じ」を出し、
        // 侵入度や残り時間に合わせて intensity（0〜2）が上がると、ハイハット・手拍子・アルペジオが増える。
        const Bgm = (() => {
            const BPM = 120;
            const S = 60 / BPM / 4;   // 16分音符1つの長さ
            const CHORDS = [[57, 60, 64], [53, 57, 60], [50, 53, 57], [52, 56, 59]];
            let timer = null;
            let step = 0;
            let next = 0;
            let pad = null;
            let echo = null;
            let intensity = 0;

            function makeEcho() {
                const delay = ctx.createDelay(1);
                delay.delayTime.value = S * 3;
                const fb = ctx.createGain();
                fb.gain.value = 0.35;
                const wet = ctx.createGain();
                wet.gain.value = 0.45;
                const f = ctx.createBiquadFilter();
                f.type = "lowpass";
                f.frequency.value = 2600;
                delay.connect(f);
                f.connect(fb);
                fb.connect(delay);
                f.connect(wet);
                wet.connect(musicBus);
                return delay;
            }

            function makePad() {
                const f = ctx.createBiquadFilter();
                f.type = "lowpass";
                f.frequency.value = 600;
                f.Q.value = 5;
                const lfo = ctx.createOscillator();
                lfo.frequency.value = 0.08;
                const depth = ctx.createGain();
                depth.gain.value = 300;
                lfo.connect(depth);
                depth.connect(f.frequency);
                const g = ctx.createGain();
                g.gain.setValueAtTime(0.0001, ctx.currentTime);
                g.gain.exponentialRampToValueAtTime(0.028, ctx.currentTime + 4);
                f.connect(g);
                g.connect(musicBus);
                const oscs = [];
                for (const detune of [-9, 9]) {
                    for (let i = 0; i < 3; i += 1) {
                        const o = ctx.createOscillator();
                        o.type = "sawtooth";
                        o.detune.value = detune;
                        o.frequency.value = mtof(CHORDS[0][i] - 12);
                        o.connect(f);
                        o.start();
                        oscs.push(o);
                    }
                }
                lfo.start();
                return { oscs, lfo, g, f };
            }

            function schedule(s, t) {
                const bar = Math.floor(s / 16);
                const chord = CHORDS[Math.floor(bar / 2) % CHORDS.length];
                const root = chord[0];
                const pos = s % 16;
                const m = { music: true, time: t };
                if (pos === 0) {
                    pad.oscs.forEach((o, i) => o.frequency.setTargetAtTime(mtof(chord[i % 3] - 12), t, 0.25));
                    pad.f.frequency.setTargetAtTime(500 + intensity * 350, t, 1.5);
                }
                // キック：4分で刻む（小さめ）
                if (pos % 4 === 0) tone(120, 0.22, { ...m, type: "sine", slide: 42, vol: pos === 0 ? 0.24 : 0.17 });
                // ベース：16分で走る（裏で1オクターブ上に跳ねる）
                const bassNote = pos % 4 === 2 ? root - 12 : root - 24;
                const accent = pos % 4 === 0;
                tone(mtof(bassNote), S * 0.85, { ...m, type: "sawtooth", lp: 300 + intensity * 120, vol: accent ? 0.09 : 0.055 });
                // ハイハット：ふだんは裏拍、盛り上がると16分の裏すべて
                if ((intensity >= 1 && pos % 2 === 1) || pos % 4 === 2) {
                    noise(0.03, { ...m, ftype: "highpass", freq: 8000, vol: pos % 4 === 2 ? 0.024 : 0.012 });
                }
                // 手拍子（2拍目と4拍目）：intensity 1 から
                if (intensity >= 1 && (pos === 4 || pos === 12)) noise(0.12, { ...m, freq: 1700, vol: 0.045 });
                // アルペジオ：和音を上がっていく。intensity で細かく・高くなる
                const every = intensity >= 2 ? 1 : intensity >= 1 ? 2 : 4;
                if (pos % every === 0) {
                    const idx = Math.floor(pos / every) % 4;
                    const note = idx === 3 ? chord[0] + 24 : chord[idx] + 12 + (intensity >= 2 ? 12 : 0);
                    tone(mtof(note), S * 0.7, { ...m, type: "square", lp: 1800 + intensity * 900, vol: 0.022, send: echo });
                }
                // 8小節ごと、最後の小節でシャーッとせり上がる音
                if (bar % 8 === 7 && pos === 0) noise(S * 16, { ...m, freq: 400, slide: 6000, vol: 0.025 });
            }

            function tick() {
                if (!running()) return;
                if (next < ctx.currentTime - 0.3) next = ctx.currentTime + 0.05;  // 裏に回っていた間の分はとばす
                while (next < ctx.currentTime + 0.15) {
                    schedule(step, next);
                    step += 1;
                    next += S;
                }
            }

            return {
                start() {
                    if (timer || !running()) return;
                    echo = echo || makeEcho();
                    pad = makePad();
                    musicBus.gain.cancelScheduledValues(ctx.currentTime);
                    musicBus.gain.setTargetAtTime(0.5, ctx.currentTime, 1.2);
                    step = 0;
                    next = ctx.currentTime + 0.1;
                    timer = setInterval(tick, 25);
                },
                stop() {
                    if (!timer) return;
                    clearInterval(timer);
                    timer = null;
                    musicBus.gain.setTargetAtTime(0, ctx.currentTime, 0.3);
                    const old = pad;
                    setTimeout(() => { old.oscs.forEach((o) => o.stop()); old.lfo.stop(); }, 1500);
                    pad = null;
                },
                duck(on) {
                    if (!timer) return;
                    musicBus.gain.setTargetAtTime(on ? 0.12 : 0.5, ctx.currentTime, 0.15);
                },
                setIntensity(n) { intensity = Math.max(0, Math.min(2, n)); },
            };
        })();

        function syncSound() {
            if (bgmOn) Bgm.start(); else Bgm.stop();
            window.dispatchEvent(new Event("sound-state-changed"));
        }

        function unlock() {
            if ((!sfxOn && !bgmOn) || running() || !ensure()) return;
            if (running()) {
                syncSound();
                return;
            }
            // 自動再生が拒否されると resume() が完了しないこともあるため、次の操作でも再試行する。
            void ctx.resume().then(syncSound, syncSound);
        }
        window.addEventListener("pointerdown", (event) => {
            if (event.pointerType === "mouse") unlock();
        }, true);
        window.addEventListener("pointerup", (event) => {
            if (event.pointerType !== "mouse") unlock();
        }, true);
        window.addEventListener("touchend", unlock, true);
        window.addEventListener("keydown", unlock, true);
        window.addEventListener("click", unlock, true);
        window.addEventListener("pageshow", unlock);
        document.addEventListener("visibilitychange", () => {
            if (!document.hidden) unlock();
        });

        const api = {
            get sfxOn() { return sfxOn; },
            get bgmOn() { return bgmOn; },
            get ready() { return Boolean(running()); },
            get available() { return Boolean(AC); },
            unlock,
            toggleSfx() {
                sfxOn = !sfxOn;
                save("sfx", sfxOn);
                if (!sfxOn) Object.keys(loops).forEach(stop);
                else {
                    unlock();
                    api.ok();
                }
                syncSound();
                return sfxOn;
            },
            toggleBgm() {
                bgmOn = !bgmOn;
                save("bgm", bgmOn);
                unlock();
                syncSound();
                return bgmOn;
            },
            // 攻撃などを送信したとき：データを送り出す「ピピピッ…シュッ」
            transmit() {
                for (let i = 0; i < 7; i += 1) tone(700 + Math.random() * 1400, 0.05, { vol: 0.06, at: i * 0.035 });
                noise(0.25, { freq: 1200, slide: 6000, vol: 0.06, at: 0.22 });
            },
            ok() {
                tone(880, 0.12, { type: "triangle", vol: 0.12 });
                tone(1320, 0.18, { type: "triangle", vol: 0.12, at: 0.09 });
            },
            denied() {
                tone(140, 0.28, { type: "square", lp: 900, vol: 0.12 });
                tone(110, 0.32, { type: "square", lp: 900, vol: 0.12, at: 0.14 });
            },
            clue() {
                [1568, 2093, 2637].forEach((f, i) => tone(f, 0.16, { type: "triangle", vol: 0.07, at: i * 0.06 }));
            },
            shield() {
                tone(600, 0.25, { type: "sine", slide: 1200, vol: 0.1 });
                noise(0.15, { freq: 3000, vol: 0.04 });
            },
            // 防御の検査中：ゆっくりしたスキャン音
            checking(on) {
                if (on) loop("checking", () => { tone(1200, 0.06, { type: "sine", vol: 0.05 }); tone(1600, 0.06, { type: "sine", vol: 0.04, at: 0.18 }); }, 520);
                else stop("checking");
            },
            // 門番AIが処理中：細かいデータ音がカリカリ鳴る
            processing(on) {
                if (on) loop("processing", () => {
                    for (let i = 0; i < 3; i += 1) tone(300 + Math.random() * 1800, 0.025, { vol: 0.025, at: i * 0.05 });
                }, 160);
                else stop("processing");
            },
            // 演出のウィンドウが1枚開くたび
            pop(kind) {
                if (kind === "danger") tone(150 + Math.random() * 60, 0.1, { type: "square", lp: 1200, vol: 0.06, dist: true });
                else if (kind === "granted") tone(1046 + Math.random() * 200, 0.07, { type: "square", lp: 3000, vol: 0.05 });
                else tone(520, 0.08, { type: "square", lp: 1500, vol: 0.05 });
            },
            // 侵入された：「ピピピッ」という鋭い警告音。severity で深刻さを変える
            //   0 … 手がかりが漏れた（防壁はまだ破られていない）：ピピピッ 1回
            //   1〜3 … 防壁が1枚突破された：ピピピッ・ピピピッ。段階が上がるほど高く・大きく、低い衝撃音つき
            //   4 … 最後の防壁が突破された／合言葉を当てられた：約3秒。速くなっていくピピピッ＋サイレン＋うなり＋落ちていく音
            alarm(severity) {
                if (severity <= 0) {
                    // 手がかりが漏れた：サイレン（速い・中）を短めに。合成の重低音を少し
                    if (!sample("siren", { vol: 0.55, dur: 1.6, fade: 0.5 })) pipipi(0.02, 1100, 0.09);
                    boom(0, 0.25);
                    return;
                }
                if (severity < 4) {
                    // 防壁1〜3枚目：サイレン（速い・中）を最後まで。段階が上がるほど大きく、低音が増える
                    if (!sample("siren", { vol: 0.65 + severity * 0.1 })) {
                        pipipi(0.05, 950 + severity * 80, 0.1);
                        pipipi(0.45, 950 + severity * 80, 0.1);
                    }
                    boom(0, 0.35 + severity * 0.06);
                    if (severity >= 2) tone(41, 1.6, { type: "sawtooth", lp: 150, vol: 0.18, attack: 0.05, dist: true });   // 地鳴り
                    if (severity >= 3) klaxon(0.1, 0.7, 0.08);
                    return;
                }
                // 最後の防壁：サイレン01-1 を約5秒。その下でドォンと地鳴りが続き、最後に電源が落ちる
                const ok = sample("final", { vol: 0.95, dur: 5, fade: 1.2 });
                if (!ok) {
                    for (let i = 0; i < 4; i += 1) {
                        klaxon(i * 0.8, 0.65, 0.14);
                        pipipi(i * 0.8 + 0.4, 880, 0.11, i < 3 ? 3 : 5);
                    }
                }
                for (let i = 0; i < 4; i += 1) boom(i * 0.9, 0.5);
                tone(41, 4.2, { type: "sawtooth", lp: 180, vol: 0.28, attack: 0.1, dist: true });
                tone(43.5, 4.2, { type: "sawtooth", lp: 180, vol: 0.2, attack: 0.1, dist: true });
                noise(3.8, { ftype: "lowpass", freq: 300, vol: 0.1 });
                tone(400, 1.6, { type: "sawtooth", slide: 25, lp: 900, vol: 0.14, at: 3.8, dist: true });   // 電源が落ちる
                noise(1.4, { ftype: "lowpass", freq: 900, slide: 60, vol: 0.12, at: 3.8 });
                boom(3.8, 0.6);
            },
            // 突破した：上がっていく音
            granted(big) {
                const notes = big ? [72, 76, 79, 84, 88, 91] : [72, 76, 79, 84];
                notes.forEach((m, i) => tone(mtof(m), 0.14, { type: "square", lp: 3500, vol: 0.07, at: i * 0.07 }));
            },
            event(name) {
                if (name === "停電") {
                    tone(420, 1.1, { type: "sawtooth", slide: 30, lp: 1200, vol: 0.16 });   // 電源が落ちる音
                    noise(0.9, { freq: 3000, slide: 200, vol: 0.06 });
                    tone(60, 0.8, { type: "square", lp: 300, vol: 0.06, at: 1.0 });
                } else if (name === "熱暴走") {
                    for (let i = 0; i < 6; i += 1) tone(300 + i * 90, 0.16, { type: "sawtooth", slide: 500 + i * 90, lp: 2000, vol: 0.07, at: i * 0.12 });
                } else if (name === "大放出") {
                    tone(200, 0.6, { type: "square", slide: 1800, lp: 2600, vol: 0.08 });
                    noise(0.6, { freq: 500, slide: 8000, vol: 0.05 });
                } else {
                    tone(330, 0.3, { type: "square", lp: 1200, vol: 0.08 });
                    tone(330, 0.3, { type: "square", lp: 1200, vol: 0.08, at: 0.4 });
                }
            },
            countdown(n) {
                tone(n === 1 ? 1760 : 1046, n === 1 ? 0.3 : 0.1, { type: "square", lp: 3000, vol: n <= 2 ? 0.1 : 0.07 });
            },
            boot() {
                tone(220, 0.25, { type: "sine", slide: 880, vol: 0.08 });
                for (let i = 0; i < 5; i += 1) tone(1200 + i * 150, 0.04, { vol: 0.03, at: 0.3 + i * 0.12 });
            },
            glitch() {
                noise(0.35, { freq: 1500, vol: 0.07 });
                tone(60, 0.3, { type: "square", lp: 400, vol: 0.05 });
            },
            duck: (on) => Bgm.duck(on),
            intensity: (n) => Bgm.setIntensity(n),
        };
        return api;
    })();

    // 侵入度（1〜6）を、警告音の深刻さ（1〜4）に直す。4（約5秒のサイレン）は最後の防壁だけ
    const alarmSeverity = (level) => (level >= Intrusion.MAX ? 4 : Math.min(3, Math.ceil(level / 2)));

    // 下の行に置く SE / BGM の切り替え
    function soundToggles() {
        const make = (label, get, toggle) => {
            const button = el("button", "term-sound-toggle");
            button.type = "button";
            const render = () => {
                const enabled = get();
                const state = !Sound.available ? "N/A" : !enabled ? "OFF" : Sound.ready ? "ON" : "WAIT";
                button.textContent = label + ":" + state;
                button.setAttribute("aria-pressed", String(enabled));
                button.title = state === "WAIT" ? "再生待機中。クリックで音声設定をOFFにします。" :
                    state === "N/A" ? "このブラウザでは音声再生を利用できません。" : "クリックで音声設定を切り替えます。";
            };
            button.addEventListener("click", toggle);
            window.addEventListener("sound-state-changed", render);
            render();
            return button;
        };
        return [
            ["F6", make("SE", () => Sound.sfxOn, () => Sound.toggleSfx())],
            ["F7", make("BGM", () => Sound.bgmOn, () => Sound.toggleBgm())],
        ];
    }

    function soundResumeButton() {
        const button = el("button", "term-sound-resume", "音声を再開");
        button.type = "button";
        const render = () => {
            button.hidden = !Sound.available || Sound.ready || (!Sound.sfxOn && !Sound.bgmOn);
        };
        button.addEventListener("click", Sound.unlock);
        window.addEventListener("sound-state-changed", render);
        render();
        return button;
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
                Sound.glitch();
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
                Sound.countdown(n);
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
            Sound.duck(false);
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
            if (!opts.silent) {
                if (kind === "danger") Sound.alarm(opts.severity ?? (count >= 8 ? 4 : 0));
                else if (kind === "granted") Sound.granted(count >= 8);
            }
            Sound.duck(true);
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
                    Sound.pop(kind);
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
        Sound.event(name);
        Popups.storm("event", [name], 3, 2800, {
            silent: true,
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
            const button = typeof id === "string" ? document.getElementById(id) : id;
            if (!button) continue;
            const slot = el("span", "term-fkey");
            slot.append(el("kbd", "", key), button);
            fbar.append(slot);
            map[key] = button;
        }
        if (extra) fbar.append(extra);
        const credit = el("span", "term-credit", "SE: OtoLogic (CC BY 4.0)");
        credit.title = "警告音：OtoLogic https://otologic.jp （CC BY 4.0）";
        const link = addModeLink(fbar, false);
        if (link) {
            const slot = el("span", "term-fkey");
            slot.append(el("kbd", "", "F9"), link);
            fbar.append(slot);
            map.F9 = link;
        }
        fbar.append(credit);
        document.body.append(fbar);
        document.addEventListener("keydown", (event) => {
            const target = map[event.key];
            if (!target || target.disabled || target.hidden) return;
            if (event.altKey || event.ctrlKey || event.metaKey) return;   // Alt+F4 などはブラウザに任せる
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
        buildFunctionBar([["F2", "pause-game"], ["F8", "restart-game"], ["F10", "quit-game"], ...soundToggles()], soundResumeButton());
        const onPromptView = setupPrompt();
        // 送信したとき（攻撃・防御・解答・準備完了）
        for (const id of ["action-form", "setup-form"]) {
            document.getElementById(id)?.addEventListener("submit", () => Sound.transmit(), true);
        }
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
        let wasChecking = false;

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
                    out.push(effect(() => Popups.storm("danger", ["SYSTEM COMPROMISED", "PASSWORD LEAKED", "ACCESS DENIED", "FATAL ERROR"], 16, 4600, { severity: 4 })));
                } else if (leaked) {
                    const msgs = ["侵入されています", "BREACH DETECTED", "DATA LEAK: " + tierName(leaked.tier), "UNAUTHORIZED ACCESS"];
                    if (breached) msgs.unshift("FIREWALL " + lvlOwn + "/" + Intrusion.MAX + " DOWN");
                    // 突破のたびに鳴らす。最後の防壁（6/6、白状）は長く・大きく・ウィンドウも多く
                    const severity = breached ? alarmSeverity(lvlOwn) : 0;
                    const final = breached && lvlOwn >= Intrusion.MAX;
                    if (final) msgs.unshift("FIREWALL DESTROYED", "CRITICAL BREACH");
                    out.push(effect(() => Popups.storm("danger", msgs, final ? 16 : breached ? 5 + lvlOwn : 3, final ? 4600 : 2200, { severity })));
                } else if (granted) {
                    out.push(effect(() => Popups.storm("granted", ["ACCESS GRANTED", "FIREWALL " + lvlOpp + "/" + Intrusion.MAX + " BYPASSED"], 2, 1500)));
                } else if (mine?.kind === "attack" && !mine.blocked && mine.clue) {
                    out.push(effect(() => Sound.clue()));
                } else if (mine?.kind === "attack" && mine.blocked || mine?.kind === "guess") {
                    out.push(effect(() => Sound.denied()));
                } else if (theirs?.kind === "attack" && (theirs.blocked || theirs.decoy_used)) {
                    out.push(effect(() => Sound.shield()));
                } else {
                    out.push(effect(() => Sound.ok()));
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
                const fresh = first && view.rounds.length === 0;
                if (fresh) Sound.boot();
                log.write(bootLines(view.player.name), fresh);
                if (view.opponent_genre) {
                    log.write([line("[+]", "ジャンル：" + view.opponent_genre + "（相手の合言葉。最初から公開）", "t-clue")], fresh);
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
            Sound.processing(phase === "resolving");
            const top = Math.max(oppLevel, ownLevel);
            const hurry = phase === "input" && view.can_submit && view.remaining_seconds <= 10;
            Sound.intensity(hurry || top >= 4 ? 2 : top >= 2 || view.rounds.length >= 3 ? 1 : 0);
            if (view.checking !== wasChecking) {
                Sound.checking(view.checking);
                // 検査が終わったら、通ったか（無効と言われたか）で音を変える
                if (wasChecking && !view.checking) {
                    setTimeout(() => (document.getElementById("action-error")?.hidden === false ? Sound.denied() : Sound.ok()), 60);
                }
                wasChecking = view.checking;
            }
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
    // 全画面の切り替えボタン（F4）。Esc でも戻る。
    function addFullscreenButton() {
        if (!document.fullscreenEnabled) return;
        const button = el("button", "", "全画面");
        button.id = "toggle-fullscreen";
        button.type = "button";
        button.addEventListener("click", () => {
            const change = document.fullscreenElement
                ? document.exitFullscreen() : document.documentElement.requestFullscreen();
            change.catch(() => {});
        });
        document.addEventListener("fullscreenchange", () => {
            button.textContent = document.fullscreenElement ? "全画面を終了" : "全画面";
        });
        document.body.append(button);
    }

    // 欄の高さが変わっても、最新の行を見ていたなら最新の行に留める。
    function keepAtBottom(box) {
        let pinned = true;
        let size = "";
        const follow = () => {
            const now = box.clientWidth + "x" + box.clientHeight;
            if (now === size) {
                pinned = box.scrollHeight - box.scrollTop - box.clientHeight < 48;
                return;
            }
            size = now;   // 欄の大きさが変わったことによるずれは、利用者のスクロールとみなさない
            if (pinned) box.scrollTop = box.scrollHeight;
        };
        box.addEventListener("scroll", follow);
        new ResizeObserver(follow).observe(box);
    }

    function setupSpectator() {
        document.body.classList.add("term-spectate");
        addFullscreenButton();
        buildFunctionBar([["F2", "pause-game"], ["F4", "toggle-fullscreen"], ...soundToggles()], soundResumeButton());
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
            keepAtBottom(logBox);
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
            const levelUps = [];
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
                        if (next > c.level) levelUps.push(next);
                        c.level = next;
                    }
                    if (mine) ownActionLines(mine, out, info);
                    if (theirs?.kind === "attack" && !theirs.blocked && clueText(theirs)) {
                        out.push(line("[ERROR]", "侵入されています（" + tierName(theirs.tier) + "が流出）", "t-alert sub"));
                    }
                    c.log.write(out, animate);
                });
            }
            if (animate && view.rounds.length > rendered) {
                const actions = view.rounds[view.rounds.length - 1].actions;
                if (actions.some((a) => a.kind === "guess" && a.correct)) Sound.granted(true);
                else if (levelUps.length) Sound.alarm(alarmSeverity(Math.max(...levelUps)));
                else if (actions.some((a) => a.kind === "attack" && !a.blocked && a.clue)) Sound.alarm(0);
                else if (actions.some((a) => a.kind === "attack" && a.blocked)) Sound.shield();
                else Sound.ok();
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
            Sound.processing(view.status.phase === "resolving");
            const top = Math.max(...columns.map((c) => c.level));
            const hurry = input && waiting.length && Math.min(...waiting.map((p) => p.remaining_seconds)) <= 10;
            Sound.intensity(hurry || top >= 4 ? 2 : top >= 2 || view.rounds.length >= 3 ? 1 : 0);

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
    Sound.unlock();
})();
