"use strict";

const STAGES = ["Listen", "Draft rules", "Preview and edit", "Approve", "Test", "Deploy", "Verify and share"];

const $ = (id) => document.getElementById(id);
const els = {
  log: $("log"), text: $("text"), send: $("send"), mic: $("mic"), form: $("composer"),
  note: $("note"), stages: $("stages"), voiceReplies: $("voiceReplies"), handsFree: $("handsFree"),
  reset: $("reset"), name: $("pv-name"), members: $("pv-members"), amount: $("pv-amount"),
};

let sessionId = null;
let busy = false;
let recognition = null;
let currentAudio = null;
let serverVoice = false;
let stage = "none"; // none | approved | tested | deployed

/* ---------- assistant avatar and interface commands ---------- */
const avatar = createAvatar($("avatar"), $("av-mouth"));
const fx = createFx($("fx"));
fx.followTheme(document.documentElement.dataset.theme || "auto");

function currentTheme() { return document.documentElement.dataset.theme || "auto"; }

function applyTheme(name) {
  clearColors();
  if (name === "auto") delete document.documentElement.dataset.theme;
  else document.documentElement.dataset.theme = name;
  try { name === "auto" ? localStorage.removeItem("stokvel-theme") : localStorage.setItem("stokvel-theme", name); } catch (_) {}
  $("themeBtn").textContent = "Theme: " + name;
  fx.followTheme(name);
}

/* Custom colours requested by the agent. Only #rrggbb ever reaches here. */
const HEX6 = /^#[0-9a-f]{6}$/i;
function rgb(hex) { return [1, 3, 5].map((i) => parseInt(hex.slice(i, i + 2), 16)); }
function lum(hex) { const [r, g, b] = rgb(hex).map((v) => { v /= 255; return v <= 0.03928 ? v / 12.92 : Math.pow((v + 0.055) / 1.055, 2.4); }); return 0.2126 * r + 0.7152 * g + 0.0722 * b; }
function contrast(a, b) { const [x, y] = [lum(a), lum(b)].sort((m, n) => n - m); return (x + 0.05) / (y + 0.05); }
function mix(a, b, t) { const [p, q] = [rgb(a), rgb(b)]; return "#" + p.map((v, i) => Math.round(v + (q[i] - v) * t).toString(16).padStart(2, "0")).join(""); }
function readableOn(bg) { return contrast(bg, "#ffffff") >= contrast(bg, "#000000") ? "#ffffff" : "#000000"; }

function applyColors(c) {
  const root = document.documentElement;
  const cur = (name) => getComputedStyle(root).getPropertyValue(name).trim();
  const bg = HEX6.test(c.background || "") ? c.background : (cur("--bg").match(HEX6) ? cur("--bg") : "#ffffff");
  let fg = HEX6.test(c.text || "") ? c.text : (cur("--fg").match(HEX6) ? cur("--fg") : readableOn(bg));
  if (contrast(bg, fg) < 3) fg = readableOn(bg);          // never let text vanish into the background
  const accent = HEX6.test(c.accent || "") ? c.accent : (cur("--accent").match(HEX6) ? cur("--accent") : fg);
  const set = (k, v) => root.style.setProperty(k, v);
  set("--bg", bg); set("--fg", fg); set("--accent", accent); set("--accent-fg", readableOn(accent));
  set("--card", mix(bg, fg, 0.07)); set("--line", mix(bg, fg, 0.25)); set("--muted", mix(bg, fg, 0.65));
  set("--accent-soft", mix(bg, accent, 0.25)); set("--user", mix(bg, accent, 0.18));
  root.style.colorScheme = lum(bg) < 0.4 ? "dark" : "light";
  $("themeBtn").textContent = "Theme: custom";
}

function clearColors() {
  const root = document.documentElement;
  ["--bg", "--fg", "--accent", "--accent-fg", "--card", "--line", "--muted", "--accent-soft", "--user"].forEach((k) => root.style.removeProperty(k));
  root.style.colorScheme = "";
}

function nextTheme() {
  const order = THEMES, i = order.indexOf(currentTheme());
  return order[(i + 1) % order.length];
}

function setAvatarVisible(on) {
  $("avatar").hidden = !on;
  $("avatarOn").checked = on;
}

/* Returns the reply text if the sentence was an interface command, else null. */
function runLocalCommand(text) {
  const cmd = parseCommand(text);
  if (!cmd) return null;
  switch (cmd.type) {
    case "theme": {
      const name = cmd.theme === "next" ? nextTheme() : cmd.theme;
      applyTheme(name); avatar.smile();
      return name === "auto" ? "Done. I am following your device's theme now." : "Done. Switched to the " + name + " theme.";
    }
    case "theme-help": return "I can do light, dark, ocean or sunset. Which one would you like?";
    case "wave": avatar.wave(); return "Hi there!";
    case "smile": avatar.smile(); return "Happy to help!";
    case "hide": setAvatarVisible(false); return "Okay, I will hide. Tick Assistant below to bring me back.";
    case "show": setAvatarVisible(true); avatar.wave(); return "I'm back!";
  }
  return null;
}

/* Interface tools requested by the agent. The server already validated them,
   but the browser checks again: only these known actions can ever run. */
function setToggle(el, on) {
  if (typeof on !== "boolean" || el.checked === on) return;
  el.checked = on;
  el.dispatchEvent(new Event("change"));
}

let newGroup = false;
function applyUiActions(actions) {
  if (!Array.isArray(actions)) return;
  for (const a of actions.slice(0, 5)) {
    if (!a || typeof a !== "object") continue;
    if (a.type === "set_theme") {
      const name = a.theme === "next" ? nextTheme() : a.theme;
      if (name === "auto" || THEMES.includes(name)) { applyTheme(name); avatar.smile(); }
    } else if (a.type === "set_colors") {
      applyColors(a); avatar.smile();
    } else if (a.type === "set_animation") {
      fx.apply(a, true); avatar.smile();
    } else if (a.type === "new_group") {
      newGroup = true;
    } else if (a.type === "set_assistant") {
      if (a.action === "hide") setAvatarVisible(false);
      else if (a.action === "show") { setAvatarVisible(true); avatar.wave(); }
      else if (a.action === "wave") avatar.wave();
      else if (a.action === "smile") avatar.smile();
    } else if (a.type === "set_voice") {
      setToggle(els.voiceReplies, a.voice_replies);
      setToggle(els.handsFree, a.hands_free);
    }
  }
}

function renderActions() {
  const box = $("actions");
  const cfg = {
    approved: ["Safety tests", "Run automated attack tests on the group before anything is deployed.", "Run safety tests"],
    tested: ["Deploy", "Tests passed. Create the group on Solana devnet (test network, no real money).", "Deploy to devnet"],
  }[stage];
  box.hidden = !cfg;
  if (!cfg) return;
  $("actions-title").textContent = cfg[0];
  $("actions-help").textContent = cfg[1];
  $("act").textContent = cfg[2];
}

async function action(path) {
  const res = await fetch("/sessions/" + sessionId + path, { method: "POST" });
  const body = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(body.detail || "Request failed (" + res.status + ")");
  return body;
}

async function runAction() {
  if (busy || !sessionId) return;
  busy = true; $("act").disabled = true;
  try {
    if (stage === "approved") {
      setNote("Running tests. This can take a few minutes...");
      const r = await action("/test");
      const rep = r.report || {};
      const note = rep.mode === "simulation"
        ? " (I ran them in simulation mode because the Solana tools are not installed here, so this checks the rules, not the on-chain program.)"
        : "";
      if (r.tests_passed) {
        stage = "tested"; renderStages("tested");
        addMessage("agent", "All safety tests passed" + note + ". Press the Deploy to devnet button when you're ready.");
      } else {
        addMessage("agent", "The safety tests failed, so I will not deploy. Nothing was created." + note + (rep.output ? "\n\n" + String(rep.output).slice(-600) : ""));
      }
    } else if (stage === "tested") {
      setNote("Deploying to devnet...");
      await action("/deploy");
      stage = "deployed"; renderStages("shared");
      await showShare();
      avatar.celebrate();
      addMessage("agent", "Your stokvel is live on devnet. Share the link below with members.");
    }
    setNote("");
  } catch (err) {
    const msg = String(err.message || err);
    addMessage("agent", "That did not work: " + msg);
    setNote(msg);
  } finally {
    busy = false; $("act").disabled = false; renderActions();
  }
}

async function showShare() {
  const res = await fetch("/sessions/" + sessionId + "/share");
  if (!res.ok) return;
  const d = await res.json();
  $("share-summary").textContent = d.summary;
  $("share-hash").textContent = d.rules_hash;
  const ul = $("share-links"); ul.replaceChildren();
  const labels = { transaction: "Creation transaction", group_account: "Group account", rules_memo: "Rules fingerprint record" };
  Object.entries(d.links).forEach(([k, href]) => {
    const li = document.createElement("li"), a = document.createElement("a");
    a.href = href; a.target = "_blank"; a.rel = "noopener"; a.textContent = labels[k] || k;
    li.appendChild(a); ul.appendChild(li);
  });
  const qr = $("share-qr");
  if (d.links.group_account) {
    qr.src = "/sessions/" + sessionId + "/qr.svg?url=" + encodeURIComponent(d.links.group_account);
    qr.hidden = false;
  } else qr.hidden = true;
  $("share").hidden = false;
  $("actions").hidden = true;
}

const SpeechRecognition = window.SpeechRecognition || window.webkitSpeechRecognition;

/* ---------- rendering (textContent only: never inject user text as HTML) ---------- */
function addMessage(who, text) {
  const div = document.createElement("div");
  div.className = "msg " + who;
  div.textContent = text;
  els.log.appendChild(div);
  els.log.scrollTop = els.log.scrollHeight;
}

function setNote(text) { els.note.textContent = text || ""; }

function renderStages(state) {
  // index of the active stage, and how many are done, for each backend state
  const progress = {
    none: [0, 0], drafting: [1, 1], awaiting_approval: [3, 3],
    approved: [4, 4], tested: [5, 5], deployed: [6, 6], shared: [7, 7],
  };
  const [active, done] = progress[state] || progress.none;
  els.stages.replaceChildren();
  STAGES.forEach((label, i) => {
    const li = document.createElement("li");
    li.textContent = label;
    if (i < done) li.className = "done";
    else if (i === active) li.className = "active";
    els.stages.appendChild(li);
  });
}

function renderPreview(spec) {
  if (!spec) return;
  els.name.textContent = spec.group_name || "-";
  els.members.textContent = spec.max_members != null ? String(spec.max_members) : "-";
  els.amount.textContent = spec.contribution_lamports != null
    ? (spec.contribution_lamports / 1e9).toLocaleString("en", { maximumFractionDigits: 9 }) + " SOL"
    : "-";
}

async function resetUi() {
  sessionId = null;
  els.log.replaceChildren();
  renderStages("none");
  renderPreview({});
  stage = "none";
  $("actions").hidden = true; $("share").hidden = true;
  await openConversation();
}

/* The assistant speaks first: the server writes the greeting. */
async function openConversation() {
  avatar.think(true);
  try {
    const res = await fetch("/chat/start", {
      method: "POST", headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ client_state: clientState() }),
    });
    if (!res.ok) throw new Error("Request failed (" + res.status + ")");
    const data = await res.json();
    sessionId = data.session_id;
    renderStages(data.state);
    addMessage("agent", data.reply);
    showBasicModeNote(data.llm === false);
    avatar.wave();
    speak(data.reply);
  } catch (err) {
    addMessage("agent", "Hi! I'm Stokvel Buddy. I couldn't reach the server just now, but you can still type to me. What would you like to call your stokvel?");
    setNote(String(err.message || err));
  } finally {
    avatar.think(false);
  }
}

let llmOn = false;   // when the language model is on, the agent handles every sentence
function showBasicModeNote(basic) {
  llmOn = !basic;
  if (basic) setNote("Basic mode: no language model key is set on the server, so I can only handle simple requests. Add GROQ_API_KEY to talk to me naturally.");
}

/* ---------- speaking ---------- */
let currentAudioUrl = null;
let speechGeneration = 0;
let cancelActiveSpeech = null;

function cancelPlayback() {
  if (cancelActiveSpeech) {
    const cancel = cancelActiveSpeech;
    cancelActiveSpeech = null;
    cancel();
  }

  if (currentAudio) {
    const audio = currentAudio;
    currentAudio = null;
    audio.pause();
  }

  if (currentAudioUrl) {
    URL.revokeObjectURL(currentAudioUrl);
    currentAudioUrl = null;
  }

  if ("speechSynthesis" in window) {
    window.speechSynthesis.cancel();
  }

  avatar.setSpeaking(false);
}

function stopSpeaking() {
  speechGeneration++;
  cancelPlayback();
}

async function speak(text) {
  if (!els.voiceReplies.checked) {
    avatar.smile();
    return;
  }

  const generation = ++speechGeneration;
  cancelPlayback();

  try {
    await speakInner(text, generation);
  } finally {
    if (generation === speechGeneration) {
      avatar.setSpeaking(false);
    }
  }
}

async function speakInner(text, generation) {
  if (serverVoice) {
    try {
      const response = await fetch("/tts", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text }),
      });

      if (response.ok) {
        const blob = await response.blob();

        if (generation !== speechGeneration) return;

        const audioUrl = URL.createObjectURL(blob);
        const audio = new Audio(audioUrl);

        currentAudioUrl = audioUrl;
        currentAudio = audio;

        const played = await new Promise((resolve) => {
          let finished = false;

          const finish = (success) => {
            if (finished) return;
            finished = true;

            if (cancelActiveSpeech === cancelThisPlayback) {
              cancelActiveSpeech = null;
            }

            resolve(success);
          };

          const cancelThisPlayback = () => finish(false);
          cancelActiveSpeech = cancelThisPlayback;

          audio.onplaying = () => {
            if (generation === speechGeneration) {
              avatar.setSpeaking(true);
            }
          };

          audio.onended = () => finish(true);
          audio.onerror = () => finish(false);

          audio.play().catch(() => finish(false));
        });

        if (currentAudio === audio) {
          currentAudio = null;
        }

        if (currentAudioUrl === audioUrl) {
          URL.revokeObjectURL(audioUrl);
          currentAudioUrl = null;
        }

        if (played || generation !== speechGeneration) return;
      }
    } catch (_) {
      // Fall back to browser speech if server speech fails.
    }
  }

  if ("speechSynthesis" in window && generation === speechGeneration) {
    await new Promise((resolve) => {
      const utterance = new SpeechSynthesisUtterance(text);
      utterance.lang = "en-ZA";

      let finished = false;

      const finish = () => {
        if (finished) return;
        finished = true;

        if (cancelActiveSpeech === cancelThisUtterance) {
          cancelActiveSpeech = null;
        }

        resolve();
      };

      const cancelThisUtterance = () => finish();
      cancelActiveSpeech = cancelThisUtterance;

      utterance.onstart = () => {
        if (generation === speechGeneration) {
          avatar.setSpeaking(true);
        }
      };

      utterance.onend = finish;
      utterance.onerror = finish;

      window.speechSynthesis.speak(utterance);
    });
  }
}

/* ---------- chat ---------- */
/* Tell the agent what the app currently looks like, so it knows the settings. */
function clientState() {
  return {
    theme: document.documentElement.style.getPropertyValue("--bg") ? "custom" : currentTheme(),
    voice_replies: !!els.voiceReplies.checked,
    hands_free: !!els.handsFree.checked,
    assistant_visible: !$("avatar").hidden,
    animation: fx.get(),
  };
}

async function post(message, withSession) {
  return fetch("/chat", {
    method: "POST", headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ message, session_id: withSession ? sessionId : null, client_state: clientState() }),
  });
}

async function send(message) {
  if (busy || !message.trim()) return;
  const local = llmOn ? null : runLocalCommand(message);
  if (local) {
    addMessage("user", message); addMessage("agent", local);
    await speak(local);
    if (els.handsFree.checked && SpeechRecognition) startListening();
    return;
  }
  busy = true; els.send.disabled = true; avatar.think(true);
  addMessage("user", message);
  try {
    let res = await post(message, true);
    if (res.status === 404 && sessionId) {   // server restarted: start fresh
      sessionId = null;
      setNote("The server restarted, so I started a new group.");
      res = await post(message, false);
    }
    if (!res.ok) throw new Error("Request failed (" + res.status + ")");
    const data = await res.json();
    sessionId = data.session_id;
    addMessage("agent", data.reply);
    newGroup = false;
    applyUiActions(data.ui_actions);
    renderPreview(data.group_spec);
    renderStages(data.state);
    // Keep the stage (tested / deployed) when the person just chats after approval.
    if (data.state === "approved") { if (stage === "none") stage = "approved"; }
    else if (data.state !== "deployed") stage = "none";
    renderActions();
    busy = false; els.send.disabled = false;
    await speak(data.reply);
    if (newGroup) { newGroup = false; await resetUi(); return; }
    if (els.handsFree.checked && SpeechRecognition) startListening();
  } catch (err) {
    addMessage("agent", "Sorry, something went wrong. Please try again.");
    setNote(String(err.message || err));
  } finally {
    busy = false; els.send.disabled = false;
  }
}

/* ---------- microphone diagnostics ---------- */
async function micCheck() {
  try {
    const stream = await navigator.mediaDevices.getUserMedia({ audio: true });
    const label = (stream.getAudioTracks()[0] || {}).label || "unknown device";
    const ctx = new (window.AudioContext || window.webkitAudioContext)();
    const an = ctx.createAnalyser();
    ctx.createMediaStreamSource(stream).connect(an);
    const buf = new Uint8Array(an.fftSize);
    let peak = 0;
    const end = Date.now() + 2000;
    while (Date.now() < end) {
      an.getByteTimeDomainData(buf);
      for (const v of buf) peak = Math.max(peak, Math.abs(v - 128));
      await new Promise((r) => setTimeout(r, 50));
    }
    stream.getTracks().forEach((t) => t.stop());
    ctx.close();
    return { label, peak };
  } catch (e) { return { error: e.name }; }
}

function explainNoSpeech() {
  setNote("Checking your microphone... speak now.");
  micCheck().then((r) => {
    if (r.error) setNote("Microphone error: " + r.error + ". Allow the mic in the browser and your system settings.");
    else if (r.peak < 3) setNote("Chrome is using '" + r.label + "' but it hears silence. Pick another mic in the address bar mic icon, or unmute it in system settings.");
    else setNote("Your mic works ('" + r.label + "'). Tap Mic, then speak straight away.");
  });
}

/* ---------- listening ---------- */
let recLang = "en-ZA";
function setMic(on) {
  els.mic.setAttribute("aria-pressed", on ? "true" : "false");
  els.mic.setAttribute("aria-label", on ? "Stop listening" : "Start listening");
  els.mic.textContent = on ? "Listening" : "Mic";
  avatar.listen(on);
}

function startListening() {
  if (!SpeechRecognition) {
    setNote("Voice input needs Chrome or Edge. You can still type.");
    return;
  }
  if (busy || recognition) return;
  stopSpeaking();
  const rec = new SpeechRecognition();
  recognition = rec;
  rec.lang = recLang; rec.interimResults = true; rec.continuous = false;
  let finalText = "";
  rec.onstart = () => { setMic(true); setNote("Listening..."); };
  rec.onresult = (e) => {
    let interim = "";
    for (let i = e.resultIndex; i < e.results.length; i++) {
      const t = e.results[i][0].transcript;
      if (e.results[i].isFinal) finalText += t; else interim += t;
    }
    els.text.value = (finalText + interim).trim();
  };
  rec.onerror = (e) => {
    if (e.error === "no-speech") { explainNoSpeech(); return; }
    if (e.error === "language-not-supported" && recLang !== "en-US") {
      recLang = "en-US"; setNote("English (South Africa) is not supported here, switched to US English. Tap Mic again."); return;
    }
    const msg = {
      "not-allowed": "Microphone blocked. Allow it in the browser, and use localhost or https.",
      "no-speech": "I didn't hear anything. Tap Mic and try again.",
      "network": "Speech recognition lost its connection.",
    }[e.error] || "Speech recognition error: " + e.error;
    setNote(msg);
  };
  rec.onend = () => {
    recognition = null; setMic(false);
    const t = finalText.trim();
    if (t) { els.text.value = ""; setNote(""); send(t); }
  };
  rec.start();
}

function stopListening() { if (recognition) recognition.stop(); }

/* ---------- wiring ---------- */
els.form.addEventListener("submit", (e) => {
  e.preventDefault();
  const t = els.text.value; els.text.value = "";
  send(t);
});
$("act").addEventListener("click", runAction);
els.mic.addEventListener("click", () => { recognition ? stopListening() : startListening(); });
els.reset.addEventListener("click", () => { stopSpeaking(); stopListening(); setNote(""); resetUi(); });
$("avatar").addEventListener("click", () => { avatar.wave(); });
$("avatarOn").addEventListener("change", (e) => setAvatarVisible(e.target.checked));
$("themeBtn").addEventListener("click", () => applyTheme(nextTheme()));
els.voiceReplies.addEventListener("change", () => { if (!els.voiceReplies.checked) stopSpeaking(); });

fetch("/voice/config").then((r) => r.json()).then((c) => { serverVoice = !!c.elevenlabs; }).catch(() => {});
if (!SpeechRecognition) setNote("Voice input needs Chrome or Edge. You can still type.");
$("themeBtn").textContent = "Theme: " + currentTheme();
fetch("/llm/status").then((r) => r.json()).then((c) => showBasicModeNote(!c.llm)).catch(() => {});
resetUi();
