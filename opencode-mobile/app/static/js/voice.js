/* ==========================================================================
   Antigravity Mobile — Opt-In Browser Voice Dictation (Never Auto-Sends)
   ========================================================================== */

(() => {
  "use strict";

  const VOICE_INPUT_KEY = "agy_voice_input";
  const VOICE_LANG_KEY = "agy_voice_lang";
  const VOICE_SILENCE_MS = 4000;
  const VOICE_INITIAL_SILENCE_MS = 8000;
  const VOICE_LONG_PRESS_MS = 450;

  const VOICE_LANG_OPTIONS = [
    ["", "Browser default"],
    ["en-US", "English (US)"],
    ["en-GB", "English (UK)"],
    ["he-IL", "עברית (Hebrew)"],
    ["es-ES", "Español"],
    ["fr-FR", "Français"],
    ["de-DE", "Deutsch"],
    ["it-IT", "Italiano"],
    ["pt-BR", "Português (BR)"],
    ["nl-NL", "Nederlands"],
    ["ru-RU", "Русский"],
    ["ar-SA", "العربية"],
    ["ja-JP", "日本語"],
    ["zh-CN", "中文 (简体)"],
  ];

  function getSpeechRecognitionCtor() {
    if (typeof window === "undefined" || window.isSecureContext === false) return null;
    return window.SpeechRecognition || window.webkitSpeechRecognition || null;
  }

  function isVoiceInputSupported() {
    return Boolean(getSpeechRecognitionCtor());
  }

  function getVoiceInputEnabled() {
    try {
      return localStorage.getItem(VOICE_INPUT_KEY) === "1";
    } catch (_) {
      return false;
    }
  }

  function getVoiceLangPreference() {
    try {
      return String(localStorage.getItem(VOICE_LANG_KEY) || "").trim();
    } catch (_) {
      return "";
    }
  }

  function getEffectiveVoiceLang() {
    return getVoiceLangPreference() || (typeof navigator !== "undefined" && navigator.language) || "en-US";
  }

  function shortVoiceLangCode(lang) {
    const base = String(lang || "en").split(/[-_]/)[0].trim();
    return (base || "EN").slice(0, 3).toUpperCase();
  }

  function joinVoiceTranscript(base, spoken) {
    const cleanSpoken = String(spoken || "").trim();
    if (!cleanSpoken) return base;
    if (!base) return cleanSpoken;
    return /\s$/.test(base) ? base + cleanSpoken : `${base} ${cleanSpoken}`;
  }

  function createVoiceController({
    els,
    onUpdateRunningUI,
    showToast,
    autoResizeInput,
    updateSendEnabled,
  }) {
    const voiceState = {
      listening: false,
      recognition: null,
      silenceTimer: null,
      baseText: "",
      langMenuOpen: false,
      longPressTimer: null,
      longPressTriggered: false,
      pressStartX: 0,
      pressStartY: 0,
    };

    function clearLongPressTimer() {
      if (voiceState.longPressTimer) {
        clearTimeout(voiceState.longPressTimer);
        voiceState.longPressTimer = null;
      }
    }

    function closeLangPopover() {
      if (!voiceState.langMenuOpen) return;
      voiceState.langMenuOpen = false;
      if (els.voiceLangPopover) {
        els.voiceLangPopover.classList.add("hidden");
      }
      if (els.btnMic) {
        els.btnMic.setAttribute("aria-expanded", "false");
      }
    }

    function renderLangPopover() {
      if (!els.voiceLangPopover) return;
      const currentPref = getVoiceLangPreference();
      const browserLang = (typeof navigator !== "undefined" && navigator.language) || "en-US";
      const frag = document.createDocumentFragment();

      const hdr = document.createElement("div");
      hdr.className = "voice-lang-popover-hdr";
      hdr.textContent = "Dictation language";
      frag.appendChild(hdr);

      VOICE_LANG_OPTIONS.forEach(([code, label]) => {
        const isSelected = currentPref === code;
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "voice-lang-opt" + (isSelected ? " active" : "");
        btn.setAttribute("role", "option");
        btn.setAttribute("aria-selected", isSelected ? "true" : "false");

        const nameSpan = document.createElement("span");
        nameSpan.className = "voice-lang-opt-label";
        nameSpan.textContent = label;

        const codeSpan = document.createElement("span");
        codeSpan.className = "voice-lang-opt-code";
        codeSpan.textContent = code || browserLang;

        const checkSpan = document.createElement("span");
        checkSpan.className = "voice-lang-opt-check";
        checkSpan.textContent = isSelected ? "✓" : "";

        btn.append(nameSpan, codeSpan, checkSpan);
        btn.addEventListener("click", (ev) => {
          ev.stopPropagation();
          setVoiceLangPreference(code);
          closeLangPopover();
          if (voiceState.listening) {
            stopVoiceInput({ reason: "lang_change" });
            showToast(`Language: ${label} — tap mic to dictate`);
          } else {
            showToast(`Voice language: ${label}`);
          }
        });
        frag.appendChild(btn);
      });

      els.voiceLangPopover.innerHTML = "";
      els.voiceLangPopover.appendChild(frag);
    }

    function openLangPopover() {
      if (!els.voiceLangPopover) return;
      renderLangPopover();
      voiceState.langMenuOpen = true;
      els.voiceLangPopover.classList.remove("hidden");
      if (els.btnMic) {
        els.btnMic.setAttribute("aria-expanded", "true");
      }
    }

    function clearVoiceSilenceTimer() {
      if (voiceState.silenceTimer) {
        clearTimeout(voiceState.silenceTimer);
        voiceState.silenceTimer = null;
      }
    }

    function armVoiceSilenceTimer(ms) {
      clearVoiceSilenceTimer();
      voiceState.silenceTimer = setTimeout(() => {
        if (voiceState.listening) {
          stopVoiceInput({ reason: "silence" });
        }
      }, ms);
    }

    function updateVoiceButtonUI() {
      if (!els.btnMic) return;
      const active = voiceState.listening;
      const lang = getEffectiveVoiceLang();
      const shortCode = shortVoiceLangCode(lang);
      els.btnMic.classList.toggle("listening", active);
      els.btnMic.setAttribute("aria-pressed", active ? "true" : "false");
      els.btnMic.setAttribute(
        "aria-label",
        active ? `Stop voice dictation (${lang})` : `Voice dictation (${lang}). Hold to change language.`
      );
      els.btnMic.title = active
        ? `Tap to pause dictation (${lang})`
        : `Voice dictation (${lang}) — hold or right-click to change language`;
      if (els.micLangBadge) {
        els.micLangBadge.textContent = shortCode;
      }
      const composer = els.btnMic.closest(".composer");
      if (composer) composer.classList.toggle("listening", active);
      if (els.voiceStatusBar) {
        els.voiceStatusBar.classList.toggle("hidden", !active);
      }
      if (els.voiceStatusLang) {
        els.voiceStatusLang.textContent = lang;
      }
      if (voiceState.langMenuOpen) {
        renderLangPopover();
      }
      if (typeof onUpdateRunningUI === "function") onUpdateRunningUI();
    }

    function syncVoiceButtonVisibility() {
      if (!els.btnMic) return;
      const show = getVoiceInputEnabled() && isVoiceInputSupported();
      els.btnMic.classList.toggle("hidden", !show);
      if (!show) closeLangPopover();
      updateVoiceButtonUI();
    }

    function setVoiceInputEnabled(enabled) {
      const on = Boolean(enabled);
      try {
        if (on) localStorage.setItem(VOICE_INPUT_KEY, "1");
        else localStorage.removeItem(VOICE_INPUT_KEY);
      } catch (_) {}
      if (!on && voiceState.listening) {
        stopVoiceInput({ reason: "disabled" });
      }
      syncVoiceButtonVisibility();
    }

    function setVoiceLangPreference(lang) {
      const clean = String(lang || "").trim();
      try {
        if (clean) localStorage.setItem(VOICE_LANG_KEY, clean);
        else localStorage.removeItem(VOICE_LANG_KEY);
      } catch (_) {}
      updateVoiceButtonUI();
    }

    function stopVoiceInput({ reason = "manual" } = {}) {
      clearVoiceSilenceTimer();
      const rec = voiceState.recognition;
      voiceState.listening = false;
      voiceState.recognition = null;
      updateVoiceButtonUI();
      if (rec) {
        try {
          rec.onresult = null;
          rec.onerror = null;
          rec.onend = null;
          rec.stop();
        } catch (_) {}
      }
      if (reason === "silence") {
        showToast("Dictation paused (silence) — tap Send when ready");
      }
    }

    function startVoiceInput() {
      const Ctor = getSpeechRecognitionCtor();
      if (!Ctor) {
        showToast("Voice dictation requires HTTPS and a supported browser");
        return;
      }
      if (voiceState.listening) {
        stopVoiceInput({ reason: "manual" });
        return;
      }

      const rec = new Ctor();
      rec.continuous = true;
      rec.interimResults = true;
      rec.lang = getEffectiveVoiceLang();

      voiceState.baseText = els.promptInput.value || "";
      voiceState.recognition = rec;
      voiceState.listening = true;
      updateVoiceButtonUI();
      armVoiceSilenceTimer(VOICE_INITIAL_SILENCE_MS);

      rec.onresult = (ev) => {
        if (!voiceState.listening) return;
        armVoiceSilenceTimer(VOICE_SILENCE_MS);
        let finalChunk = "";
        let interimChunk = "";
        for (let i = 0; i < ev.results.length; i++) {
          const res = ev.results[i];
          const txt = res && res[0] ? String(res[0].transcript || "") : "";
          if (res && res.isFinal) {
            finalChunk += txt;
          } else {
            interimChunk += txt;
          }
        }
        const combined = (finalChunk + interimChunk).trim();
        els.promptInput.value = joinVoiceTranscript(voiceState.baseText, combined);
        autoResizeInput();
        updateSendEnabled();
      };

      rec.onerror = (ev) => {
        const err = (ev && ev.error) || "";
        if (err === "not-allowed" || err === "service-not-allowed") {
          showToast("Microphone blocked — allow mic access over HTTPS");
        } else if (err === "audio-capture") {
          showToast("No microphone available");
        } else if (err && err !== "no-speech" && err !== "aborted") {
          showToast(`Dictation error: ${err}`);
        }
        if (voiceState.listening) {
          stopVoiceInput({ reason: "error" });
        }
      };

      rec.onend = () => {
        if (voiceState.listening) {
          clearVoiceSilenceTimer();
          voiceState.listening = false;
          voiceState.recognition = null;
          updateVoiceButtonUI();
        }
      };

      try {
        rec.start();
      } catch (_) {
        stopVoiceInput({ reason: "error" });
        showToast("Could not start voice dictation");
      }
    }

    if (els.btnMic) {
      els.btnMic.addEventListener("pointerdown", (ev) => {
        if (ev.button && ev.button !== 0) return;
        clearLongPressTimer();
        voiceState.longPressTriggered = false;
        voiceState.pressStartX = ev.clientX || 0;
        voiceState.pressStartY = ev.clientY || 0;
        voiceState.longPressTimer = setTimeout(() => {
          voiceState.longPressTimer = null;
          voiceState.longPressTriggered = true;
          try {
            if (navigator.vibrate) navigator.vibrate(12);
          } catch (_) {}
          openLangPopover();
        }, VOICE_LONG_PRESS_MS);
      });
      els.btnMic.addEventListener("pointermove", (ev) => {
        if (!voiceState.longPressTimer) return;
        const dx = (ev.clientX || 0) - voiceState.pressStartX;
        const dy = (ev.clientY || 0) - voiceState.pressStartY;
        if (Math.hypot(dx, dy) > 12) {
          clearLongPressTimer();
        }
      });
      ["pointerup", "pointercancel", "pointerleave"].forEach((evtName) => {
        els.btnMic.addEventListener(evtName, clearLongPressTimer);
      });
      els.btnMic.addEventListener("contextmenu", (ev) => {
        ev.preventDefault();
        clearLongPressTimer();
        if (!voiceState.langMenuOpen) openLangPopover();
      });
      els.btnMic.addEventListener("click", () => {
        clearLongPressTimer();
        if (voiceState.longPressTriggered) {
          voiceState.longPressTriggered = false;
          return;
        }
        if (voiceState.langMenuOpen) {
          closeLangPopover();
          return;
        }
        if (voiceState.listening) stopVoiceInput({ reason: "manual" });
        else startVoiceInput();
      });
    }
    if (els.btnVoicePause) {
      els.btnVoicePause.addEventListener("click", () => {
        if (voiceState.listening) stopVoiceInput({ reason: "manual" });
      });
    }
    document.addEventListener("click", (ev) => {
      if (!voiceState.langMenuOpen) return;
      const target = ev.target;
      if (
        (els.voiceLangPopover && els.voiceLangPopover.contains(target)) ||
        (els.btnMic && els.btnMic.contains(target))
      ) {
        return;
      }
      closeLangPopover();
    });
    document.addEventListener("keydown", (ev) => {
      if (ev.key === "Escape" && voiceState.langMenuOpen) {
        closeLangPopover();
      }
    });
    document.addEventListener("visibilitychange", () => {
      if (document.hidden) {
        clearLongPressTimer();
        closeLangPopover();
        if (voiceState.listening) {
          stopVoiceInput({ reason: "hidden" });
        }
      }
    });

    return {
      isListening: () => voiceState.listening,
      setEnabled: setVoiceInputEnabled,
      setLang: setVoiceLangPreference,
      syncButtonVisibility: syncVoiceButtonVisibility,
      updateButtonUI: updateVoiceButtonUI,
      start: startVoiceInput,
      stop: stopVoiceInput,
    };
  }

  window.AgVoice = {
    VOICE_INPUT_KEY,
    VOICE_LANG_KEY,
    VOICE_SILENCE_MS,
    VOICE_LANG_OPTIONS,
    isVoiceInputSupported,
    getVoiceInputEnabled,
    getVoiceLangPreference,
    getEffectiveVoiceLang,
    createVoiceController,
  };
})();
