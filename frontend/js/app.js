/* JARVIS dashboard controller — vanilla JS, RAM-friendly */
(function () {
  "use strict";

  const $ = (id) => document.getElementById(id);
  const log = $("chat-log");
  const form = $("chat-form");
  const input = $("chat-text");
  const micBtn = $("btn-mic");
  const speakBtn = $("btn-speak");
  const voiceHint = $("voice-hint");
  const confirmBar = $("confirm-bar");
  const confirmText = $("confirm-text");

  const state = {
    speakEnabled: true,
    recording: false,
    mediaRecorder: null,
    chunks: [],
    audioCtx: null,
    analyser: null,
    micStream: null,
    waveRaf: null,
    pendingConfirm: false,
    recognition: null,
    finalTranscript: "",
  };

  // ------------------------------------------------------------ helpers

  function addMsg(text, who, opts) {
    opts = opts || {};
    const el = document.createElement("div");
    el.className = "msg " + who + (opts.cls ? " " + opts.cls : "");
    const body = document.createElement("div");
    body.className = "msg-body";
    body.textContent = text;
    el.appendChild(body);
    if (opts.meta) {
      const meta = document.createElement("span");
      meta.className = "meta";
      meta.textContent = opts.meta;
      el.appendChild(meta);
    }
    log.appendChild(el);
    log.scrollTop = log.scrollHeight;
    return el;
  }

  async function api(path, opts) {
    const r = await fetch(path, opts);
    if (!r.ok && opts && opts.throwOnErr) throw new Error(r.status);
    return r.json();
  }

  // ------------------------------------------------------------ status

  async function checkHealth() {
    try {
      const j = await api("/health");
      $("dot-server").className = "conn-dot online";
      $("lbl-server").textContent = "ONLINE";
      const aiDot = $("dot-ai");
      aiDot.className = "conn-dot " + (j.ai_configured ? "online" : "warn");
      $("lbl-ai").textContent = j.ai_configured ? "AI READY" : "NO API KEY";
    } catch (e) {
      $("dot-server").className = "conn-dot offline";
      $("lbl-server").textContent = "OFFLINE";
      $("dot-ai").className = "conn-dot offline";
      $("lbl-ai").textContent = "OFFLINE";
    }
  }

  async function refreshVoiceStatus() {
    try {
      const s = await api("/voice/status");
      const listening = s.wake_word && s.wake_word.listening;
      $("dot-mic").className = "conn-dot " + (state.recording ? "warn" : listening ? "online" : "offline");
      $("lbl-mic").textContent = state.recording ? "RECORDING" : listening ? "WAKE ARMED" : "MIC IDLE";
      const mic = $("mic-status");
      if (state.recording) { mic.textContent = "LISTENING"; mic.className = "mic-status live"; }
      else if (listening) { mic.textContent = "WAKE WORD ARMED"; mic.className = "mic-status live"; }
      else { mic.textContent = "STANDBY"; mic.className = "mic-status"; }
    } catch (e) { /* offline */ }
  }

  // ------------------------------------------------------------ telemetry

  function setBar(id, pct) {
    const el = $(id);
    if (!el) return;
    el.style.width = Math.max(0, Math.min(100, pct)) + "%";
    el.classList.toggle("hot", pct > 80);
  }

  async function refreshStats() {
    try {
      const s = await api("/api/system");
      $("stat-cpu").textContent = s.cpu.cpu_percent + "%";
      setBar("bar-cpu", s.cpu.cpu_percent);
      $("stat-ram").textContent = s.ram.available_gb + " GB free";
      setBar("bar-ram", s.ram.percent_used);
      $("stat-disk").textContent = s.disk.free_gb + " GB free";
      setBar("bar-disk", s.disk.percent_used);
      if (s.battery) {
        $("stat-batt").textContent = Math.round(s.battery.percent) + "%" + (s.battery.power_plugged ? " ⚡" : "");
        setBar("bar-batt", s.battery.percent);
      } else {
        $("stat-batt").textContent = "N/A";
      }
      $("stat-uptime").textContent = s.uptime;
      const mb = (b) => (b / 1048576).toFixed(0) + " MB";
      $("stat-net").textContent = "↓ " + mb(s.network.bytes_recv) + " · ↑ " + mb(s.network.bytes_sent);
    } catch (e) { /* offline */ }
  }

  async function refreshReminders() {
    try {
      const j = await api("/api/reminders");
      const list = $("reminder-list");
      list.innerHTML = "";
      const items = (j.reminders || []).slice(0, 6);
      if (!items.length) {
        list.innerHTML = '<li class="muted">No pending reminders</li>';
        return;
      }
      for (const r of items) {
        const li = document.createElement("li");
        li.textContent = r.title;
        const when = document.createElement("span");
        when.className = "when";
        when.textContent = (r.datetime || "").replace("T", " ").slice(0, 16);
        li.appendChild(when);
        list.appendChild(li);
      }
    } catch (e) { /* offline */ }
  }

  // ------------------------------------------------------------ launcher

  const ICONS = {
    firefox: "🌐", vscode: "📝", terminal: "⌨️", youtube: "▶️",
    google: "🔍", filemanager: "📁", editor: "📄",
    home: "🏠", downloads: "⬇️", documents: "📑", workspace: "🛠️",
    desktop: "🖥️", pictures: "🖼️", music: "🎵", videos: "🎬", jarvis: "🤖",
  };

  async function buildLauncher() {
    try {
      const j = await api("/api/apps");
      const grid = $("launcher-grid");
      grid.innerHTML = "";
      const mk = (label, command) => {
        const b = document.createElement("button");
        b.className = "launch-btn";
        b.innerHTML = '<span class="ico">' + (ICONS[command] || "⚡") + "</span>" + label;
        b.addEventListener("click", () => {
          const key = command;
          const isFolder = (j.folders || []).indexOf(key) >= 0;
          sendMessage(isFolder ? "open my " + key : "open " + key);
        });
        grid.appendChild(b);
      };
      for (const a of j.apps || []) mk(a.description.split(" ")[0], a.key);
      for (const f of j.folders || []) mk(f.charAt(0).toUpperCase() + f.slice(1), f);
    } catch (e) { /* offline */ }
  }

  // ------------------------------------------------------- browser panel

  function updateBrowserPanel(b) {
    if (!b) return;
    const stateEl = $("br-state");
    const s = String(b.state || "idle").toLowerCase();
    stateEl.textContent = b.status || "IDLE";
    stateEl.className = "br-state " + s;
    $("br-backend").textContent = !b.automation_enabled
      ? "FALLBACK"
      : b.session_active
        ? String(b.backend || "selenium").toUpperCase()
        : "READY";
    $("br-site").textContent = b.site
      ? "SITE: " + String(b.site).toUpperCase()
      : "No site open";
    const urlEl = $("br-url");
    urlEl.textContent = b.url || "—";
    urlEl.title = b.url || "";
    $("br-tabs").textContent = b.tab_count
      ? "TAB " + (b.tab_index || "?") + "/" + b.tab_count
      : "TABS –";
    $("br-title").textContent = b.title || "";
    $("br-last").textContent =
      s === "failed" && b.last_error ? b.last_error : b.last_action || "—";
  }

  async function refreshBrowser() {
    try {
      updateBrowserPanel(await api("/api/browser"));
    } catch (e) { /* offline */ }
  }

  document.querySelectorAll(".br-btn").forEach((btn) => {
    btn.addEventListener("click", () => sendMessage(btn.dataset.cmd || ""));
  });

  // ------------------------------------------------------------ chat

  function showConfirmation(summary) {
    state.pendingConfirm = true;
    confirmText.textContent = summary + " — proceed?";
    confirmBar.classList.remove("hidden");
  }
  function hideConfirmation() {
    state.pendingConfirm = false;
    confirmBar.classList.add("hidden");
  }
  $("confirm-yes").addEventListener("click", () => { hideConfirmation(); sendMessage("yes"); });
  $("confirm-no").addEventListener("click", () => { hideConfirmation(); sendMessage("no"); });

  async function sendMessage(text) {
    text = (text || "").trim();
    if (!text) return;
    addMsg(text, "user");
    input.value = "";
    const pending = addMsg("…", "assistant");
    const body = pending.querySelector(".msg-body");
    try {
      const j = await api("/chat", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ message: text }),
      });
      body.textContent = j.reply || j.detail || "No response.";
      if (j.browser) updateBrowserPanel(j.browser);
      if (j.intent === "close_website") {
        closeWebsite();
      } else if (j.needs_confirmation && j.confirmation) {
        pending.classList.add("pending");
        showConfirmation(j.confirmation.summary || "Confirm action");
      } else if (j.intent === "confirm") {
        hideConfirmation();
      }
      if (state.speakEnabled && j.reply) speakText(j.reply);
      refreshReminders();
    } catch (e) {
      body.textContent = "Connection error — is the server running?";
      pending.classList.add("error");
    }
  }

  form.addEventListener("submit", (ev) => { ev.preventDefault(); sendMessage(input.value); });

  async function speakText(text) {
    try {
      await api("/voice/speak", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ text: text.slice(0, 500) }),
      });
    } catch (e) { /* TTS unavailable */ }
  }

  speakBtn.addEventListener("click", () => {
    state.speakEnabled = !state.speakEnabled;
    speakBtn.classList.toggle("toggled", state.speakEnabled);
    if (!state.speakEnabled) api("/voice/stop", { method: "POST" });
  });

  // ------------------------------------------------------------ microphone

  const SpeechRec = window.SpeechRecognition || window.webkitSpeechRecognition;

  async function startRecording() {
    if (state.recording) return;
    // barge-in: a new voice command interrupts current speech immediately
    api("/voice/stop", { method: "POST" });
    try {
      state.micStream = await navigator.mediaDevices.getUserMedia({
        audio: { echoCancellation: true, noiseSuppression: true },
      });
    } catch (e) {
      addMsg("Microphone access denied by the browser.", "system");
      return;
    }
    state.recording = true;
    micBtn.classList.add("recording");
    voiceHint.classList.remove("hidden");
    refreshVoiceStatus();

    // waveform analyser (visual only)
    state.audioCtx = state.audioCtx || new (window.AudioContext || window.webkitAudioContext)();
    const src = state.audioCtx.createMediaStreamSource(state.micStream);
    state.analyser = state.audioCtx.createAnalyser();
    state.analyser.fftSize = 256;
    src.connect(state.analyser);

    if (SpeechRec) {
      startLiveTranscription();
      return;
    }

    startFallbackRecording();
  }

  // Record → transcribe once on stop (Firefox, or when live service is unreachable)
  function startFallbackRecording() {
    state.chunks = [];
    state.mediaRecorder = new MediaRecorder(state.micStream);
    state.mediaRecorder.ondataavailable = (e) => { if (e.data.size) state.chunks.push(e.data); };
    state.mediaRecorder.onstop = onRecordingStop;
    state.mediaRecorder.start();
  }

  // Live dictation: words appear in the input box while you speak.
  function startLiveTranscription() {
    let baseValue = input.value.trim() ? input.value.trim() + " " : "";
    state.finalTranscript = "";

    const rec = new SpeechRec();
    rec.continuous = true;
    rec.interimResults = true;
    rec.lang = "en-IN";

    rec.onresult = (e) => {
      let interim = "";
      for (let i = e.resultIndex; i < e.results.length; i++) {
        const r = e.results[i];
        if (r.isFinal) {
          const chunk = r[0].transcript.trim();
          const stripped = stripSendCmd(chunk);
          if (stripped !== null) {
            const toSend = (baseValue + state.finalTranscript + stripped)
              .replace(/\s+/g, " ")
              .trim();
            state.finalTranscript = "";
            baseValue = "";
            if (toSend) sendMessage(toSend);
            continue;
          }
          if (CLOSE_CMD.test(chunk)) {
            closeWebsite();
            continue;
          }
          const full = (baseValue + state.finalTranscript + chunk)
            .replace(/\s+/g, " ")
            .trim();
          if (autoSendTarget(full)) {
            state.finalTranscript = "";
            baseValue = "";
            sendMessage(full);
            continue;
          }
          state.finalTranscript += chunk + " ";
        } else {
          interim += r[0].transcript;
        }
      }
      const text = (baseValue + state.finalTranscript + interim)
        .replace(/\s+/g, " ")
        .trim();
      input.value = text;
      input.focus();
      input.setSelectionRange(input.value.length, input.value.length);
    };

    rec.onerror = (e) => {
      if (e.error === "no-speech" || e.error === "aborted") return;
      // Live service unreachable (offline / blocked) — record locally instead.
      if (
        (e.error === "network" || e.error === "service-not-allowed") &&
        state.recognition === rec
      ) {
        state.recognition = null;
        try { rec.stop(); } catch (_) { /* already stopped */ }
        addMsg(
          "Live transcription unavailable (" + e.error + ") — recording; transcript when you stop.",
          "system"
        );
        startFallbackRecording();
        return;
      }
      addMsg("Live transcription error: " + e.error, "system");
    };

    // Chrome may stop on silence — restart while the mic is still armed.
    rec.onend = () => {
      if (state.recording && state.recognition === rec) {
        try { rec.start(); } catch (_) { /* already starting */ }
      }
    };

    try {
      rec.start();
    } catch (_) {
      addMsg("Could not start live transcription — recording instead.", "system");
      startFallbackRecording();
      return;
    }
    state.recognition = rec;
  }

  function stopRecording() {
    if (!state.recording) return;
    state.recording = false;
    micBtn.classList.remove("recording");
    voiceHint.classList.add("hidden");
    refreshVoiceStatus();

    if (state.recognition) {
      const rec = state.recognition;
      state.recognition = null;
      try { rec.stop(); } catch (_) { /* already stopped */ }
    }
    if (state.mediaRecorder && state.mediaRecorder.state !== "inactive") {
      state.mediaRecorder.stop();
    }
    if (state.micStream) {
      state.micStream.getTracks().forEach((t) => t.stop());
      state.micStream = null;
    }
  }

  const SEND_CMD = /^(send|submit|send it|submit it|send this|send message|send msg|go ahead)[.!]?$/i;
  // Dashboard close — must NOT swallow browser-tab commands
  // ("close browser/current/active tab" goes to JARVIS instead).
  const CLOSE_CMD = /^(?:please\s+)?(?:close|shut)\b(?![\s\S]*\b(?:current|active|browser)\s+tab\b).*\b(?:website|site|page|tab|dashboard|jarvis)\b/i;

  // Continuous voice: whole utterance must match (anchored) to auto-send
  // without needing "send" / "submit". Anything else keeps accumulating.
  const AUTO_SEND = [
    /^(?:hey\s+|ok\s+|okay\s+)*jarvis[,\s]+\S.*/i,
    /^(?:open|go\s+to|launch|visit|navigate\s+to|take\s+me\s+to|bring\s+up)\s+.+/i,
    /^(?:search|find|look\s+up|google)\s+(?:for\s+)?\S.*/i,
    /^(?:scroll|read|click|tap|press|zoom|repeat|close|shut|switch|next|previous|prev|stop|take|refresh|reload)\b.*/i,
    /^(?:back|forward|home|homepage)\b.*/i,
    /^(?:new\s+tab|tab\s+\d+|close\s+tab)\b.*/i,
    /^(?:\d+(?:st|nd|rd|th)?\s+(?:result|results|link|video|one)\b)/i,
    /^(?:first|second|third|fourth|fifth)\s+(?:result|link|video|one)\b/i,
    /(?:pannunga|pannu|பண்ணுங்க|பண்ணு|திற|தேடு)\s*[.!?]?\s*$/i
  ];

  function autoSendTarget(full) {
    const t = (full || "").trim();
    if (!t || t.length > 220) return false;
    return AUTO_SEND.some((re) => re.test(t));
  }

  function closeWebsite() {
    window.close();
    if (!window.closed) {
      addMsg("I can't close this tab automatically — press Ctrl+W to close it.", "system");
    }
  }

  // If text ends with a voice-send command, return the text without it; else null.
  function stripSendCmd(text) {
    const words = text.trim().split(/\s+/);
    for (let n = 1; n <= words.length; n++) {
      const suffix = words.slice(words.length - n).join(" ");
      if (SEND_CMD.test(suffix)) {
        return words.slice(0, words.length - n).join(" ");
      }
    }
    return null;
  }

  function handleDictation(text) {
    const t = text.trim();
    if (!t) return;
    const stripped = stripSendCmd(t);
    if (stripped !== null) {
      const toSend = (input.value + " " + stripped).replace(/\s+/g, " ").trim();
      if (toSend) sendMessage(toSend);
      else input.value = "";
      return;
    }
    if (CLOSE_CMD.test(t)) {
      closeWebsite();
      return;
    }
    const full = (input.value.trim() + " " + t).replace(/\s+/g, " ").trim();
    if (autoSendTarget(full)) {
      sendMessage(full);
      input.value = "";
      return;
    }
    input.value = full;
    input.focus();
    input.setSelectionRange(input.value.length, input.value.length);
  }

  async function onRecordingStop() {
    const blob = new Blob(state.chunks, { type: state.mediaRecorder.mimeType || "audio/webm" });
    if (blob.size < 500) return;
    const fd = new FormData();
    fd.append("file", blob, "speech.webm");
    const pending = addMsg("… transcribing", "system");
    try {
      const j = await api("/voice/transcribe", { method: "POST", body: fd });
      pending.remove();
      if (j.success && j.text) {
        handleDictation(j.text);
      } else {
        addMsg("Transcription failed: " + (j.error || "unknown"), "system");
      }
    } catch (e) {
      pending.remove();
      addMsg("Transcription request failed.", "system");
    }
  }

  micBtn.addEventListener("click", () => (state.recording ? stopRecording() : startRecording()));
  window.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && state.recording) stopRecording();
  });

  // ------------------------------------------------------------ history

  async function loadHistory() {
    try {
      const j = await api("/api/conversation?limit=200");
      const items = (j.history || []).slice().reverse();
      if (!items.length) return;
      log.innerHTML = "";
      for (const h of items) {
        addMsg(h.content, h.role === "user" ? "user" : "assistant");
      }
    } catch (e) { /* offline */ }
  }

  // ------------------------------------------------------------ canvases

  function animateCore() {
    const c = $("core-canvas");
    const ctx = c.getContext("2d");
    const cx = c.width / 2, cy = c.height / 2;
    let t = 0;
    function frame() {
      t += 0.016;
      ctx.clearRect(0, 0, c.width, c.height);
      const glow = 0.55 + 0.45 * Math.sin(t * 2);

      // outer rotating arcs
      for (let i = 0; i < 3; i++) {
        const start = t * (0.6 + i * 0.25) + i * 2.1;
        ctx.beginPath();
        ctx.arc(cx, cy, 92 - i * 14, start, start + 1.6 + i * 0.3);
        ctx.strokeStyle = "rgba(34, 211, 238," + (0.25 + 0.2 * glow) + ")";
        ctx.lineWidth = 2.5;
        ctx.stroke();
      }
      // core
      const grad = ctx.createRadialGradient(cx, cy, 4, cx, cy, 46);
      grad.addColorStop(0, "rgba(165, 243, 252," + (0.75 * glow + 0.25) + ")");
      grad.addColorStop(0.4, "rgba(34, 211, 238," + (0.4 * glow) + ")");
      grad.addColorStop(1, "rgba(8, 47, 73, 0.1)");
      ctx.beginPath();
      ctx.arc(cx, cy, 46, 0, Math.PI * 2);
      ctx.fillStyle = grad;
      ctx.fill();
      ctx.strokeStyle = "rgba(103, 232, 249," + (0.5 + 0.4 * glow) + ")";
      ctx.lineWidth = 1.5;
      ctx.stroke();

      // ticks
      for (let i = 0; i < 24; i++) {
        const a = (i / 24) * Math.PI * 2 + t * 0.3;
        const r1 = 100, r2 = i % 6 === 0 ? 110 : 105;
        ctx.beginPath();
        ctx.moveTo(cx + Math.cos(a) * r1, cy + Math.sin(a) * r1);
        ctx.lineTo(cx + Math.cos(a) * r2, cy + Math.sin(a) * r2);
        ctx.strokeStyle = "rgba(34, 211, 238, .45)";
        ctx.lineWidth = 1;
        ctx.stroke();
      }
      requestAnimationFrame(frame);
    }
    frame();
  }

  function animateWave() {
    const c = $("wave-canvas");
    const ctx = c.getContext("2d");
    let phase = 0;
    function frame() {
      phase += 0.05;
      ctx.clearRect(0, 0, c.width, c.height);
      ctx.beginPath();
      const w = c.width, h = c.height;
      if (state.analyser && state.recording) {
        const data = new Uint8Array(state.analyser.frequencyBinCount);
        state.analyser.getByteTimeDomainData(data);
        for (let i = 0; i < w; i++) {
          const v = data[Math.floor((i / w) * data.length)] / 128 - 1;
          const y = h / 2 + v * h * 0.9;
          i === 0 ? ctx.moveTo(i, y) : ctx.lineTo(i, y);
        }
      } else {
        for (let i = 0; i < w; i++) {
          const y = h / 2 +
            Math.sin(i * 0.045 + phase) * 7 * Math.sin(phase * 0.4) +
            Math.sin(i * 0.013 - phase * 0.7) * 4;
          i === 0 ? ctx.moveTo(i, y) : ctx.lineTo(i, y);
        }
      }
      ctx.strokeStyle = state.recording ? "#67e8f9" : "rgba(34, 211, 238, .55)";
      ctx.lineWidth = 1.6;
      ctx.shadowColor = "rgba(34, 211, 238, .8)";
      ctx.shadowBlur = state.recording ? 8 : 3;
      ctx.stroke();
      ctx.shadowBlur = 0;
      requestAnimationFrame(frame);
    }
    frame();
  }

  // ------------------------------------------------------------ boot

  checkHealth();
  refreshStats();
  refreshReminders();
  refreshVoiceStatus();
  refreshBrowser();
  buildLauncher();
  loadHistory();
  animateCore();
  animateWave();

  setInterval(checkHealth, 15000);
  setInterval(refreshStats, 6000);
  setInterval(refreshVoiceStatus, 4000);
  setInterval(refreshReminders, 60000);
  setInterval(refreshBrowser, 3000);
})();
