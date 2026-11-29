/**
 * Voice-First Web App Frontend
 *
 * Flow:
 * 1. User selects a language (en-IN, hi-IN, ta-IN) and taps the mic button.
 * 2. Browser Web Speech API (SpeechRecognition) captures speech and streams
 *    interim + final transcripts into the UI.
 * 3. Final transcript is sent to POST /api/process.
 * 4. Returned reply is displayed and spoken aloud via speechSynthesis in the
 *    same language.
 */

(() => {
  const SpeechRecognition =
    window.SpeechRecognition || window.webkitSpeechRecognition;

  const micBtn = document.getElementById("mic-btn");
  const statusText = document.getElementById("status-text");
  const transcriptText = document.getElementById("transcript-text");
  const replyText = document.getElementById("reply-text");
  const langButtons = document.querySelectorAll(".lang-btn");

  let selectedLang = "en-IN";
  let isListening = false;
  let recognition = null;

  // Disable mic if the browser does not support Web Speech API.
  if (!SpeechRecognition) {
    micBtn.disabled = true;
    statusText.textContent =
      "SpeechRecognition is not supported in this browser. Please use Google Chrome.";
    return;
  }

  /** Update UI state when switching languages. */
  langButtons.forEach((btn) => {
    btn.addEventListener("click", () => {
      if (isListening) {
        recognition.stop();
      }
      langButtons.forEach((b) => b.classList.remove("active"));
      btn.classList.add("active");
      selectedLang = btn.dataset.lang;
      statusText.textContent = `Language set to ${selectedLang}. Tap the mic to speak.`;
    });
  });

  /** Speak the backend reply aloud in the active language. */
  function speakReply(text, lang) {
    if (!("speechSynthesis" in window)) {
      return;
    }

    // Cancel any ongoing speech before speaking the new reply.
    window.speechSynthesis.cancel();

    const utterance = new SpeechSynthesisUtterance(text);
    utterance.lang = lang;

    // Prefer a browser voice matching the exact BCP-47 language tag if available.
    const voices = window.speechSynthesis.getVoices();
    const matchedVoice =
      voices.find((v) => v.lang === lang) ||
      voices.find((v) => v.lang.startsWith(lang.split("-")[0]));
    if (matchedVoice) {
      utterance.voice = matchedVoice;
    }

    utterance.onstart = () => {
      statusText.textContent = "Speaking reply...";
    };
    utterance.onend = () => {
      statusText.textContent = "Tap the mic to speak";
    };

    window.speechSynthesis.speak(utterance);
  }

  /** Send the final transcript to the backend and render/speak the reply. */
  async function processTranscript(transcript, lang) {
    statusText.textContent = "Processing...";
    try {
      const response = await fetch("/api/process", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ transcript, language: lang }),
      });

      if (!response.ok) {
        throw new Error(`Server returned ${response.status}`);
      }

      const data = await response.json();
      replyText.textContent = data.reply;
      replyText.classList.remove("placeholder");

      speakReply(data.reply, data.language || lang);
    } catch (err) {
      console.error("Error calling /api/process:", err);
      statusText.textContent = "Failed to reach backend. Please try again.";
    }
  }

  /** Initialize a fresh SpeechRecognition instance for the current utterance. */
  function startListening() {
    window.speechSynthesis?.cancel();

    recognition = new SpeechRecognition();
    recognition.lang = selectedLang;
    recognition.interimResults = true;
    recognition.maxAlternatives = 1;

    let finalTranscript = "";

    recognition.onstart = () => {
      isListening = true;
      micBtn.classList.add("listening");
      micBtn.setAttribute("aria-pressed", "true");
      micBtn.setAttribute("aria-label", "Stop listening");
      statusText.textContent = `Listening (${selectedLang})...`;
      transcriptText.textContent = "Listening...";
      transcriptText.classList.remove("placeholder");
    };

    recognition.onresult = (event) => {
      let interim = "";
      for (let i = event.resultIndex; i < event.results.length; i++) {
        const piece = event.results[i][0].transcript;
        if (event.results[i].isFinal) {
          finalTranscript += piece;
        } else {
          interim += piece;
        }
      }
      // Show live interim + final text while the user speaks.
      transcriptText.textContent = (finalTranscript + interim).trim() || "Listening...";
    };

    recognition.onerror = (event) => {
      console.error("SpeechRecognition error:", event.error);
      statusText.textContent = `Mic error: ${event.error}`;
    };

    recognition.onend = () => {
      isListening = false;
      micBtn.classList.remove("listening");
      micBtn.setAttribute("aria-pressed", "false");
      micBtn.setAttribute("aria-label", "Start listening");

      const textToSend = finalTranscript.trim();
      if (textToSend) {
        processTranscript(textToSend, selectedLang);
      } else if (!statusText.textContent.startsWith("Mic error")) {
        statusText.textContent = "No speech detected. Tap the mic to try again.";
      }
    };

    recognition.start();
  }

  micBtn.addEventListener("click", () => {
    if (isListening && recognition) {
      recognition.stop();
    } else {
      startListening();
    }
  });
})();
