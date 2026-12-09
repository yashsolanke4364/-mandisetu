/**
 * Text-to-speech, for farmers who would rather hear a result than read it.
 *
 * This is an accessibility feature with a specific user in mind: someone who
 * reads slowly, or not at all, in the script their language uses. The advisor
 * already writes its answer in that language; this reads it out.
 *
 * It is strictly progressive enhancement. `isSupported()` is checked before any
 * button is rendered, so a browser without the Web Speech API simply never
 * shows the control rather than showing one that does nothing.
 *
 * @module lib/voice
 */

import { LANGUAGES } from './i18n.js';

let currentUtterance = null;

/** Whether this browser can speak at all. */
export function isSupported() {
  return typeof window !== 'undefined' && 'speechSynthesis' in window;
}

function voiceLocale(code) {
  return LANGUAGES.find((l) => l.code === code)?.locale ?? 'en-IN';
}

/**
 * Speak `text` in `language`, cancelling anything already being spoken.
 *
 * @param {string} text
 * @param {string} language - Two-letter code.
 * @param {{onEnd?: () => void}} [handlers]
 * @returns {boolean} false when speech is unavailable.
 */
export function speak(text, language, { onEnd } = {}) {
  if (!isSupported() || !text) return false;

  stop();
  const utterance = new SpeechSynthesisUtterance(text);
  utterance.lang = voiceLocale(language);
  utterance.rate = 0.95; // A little slower than default: these are numbers.
  utterance.pitch = 1;

  // Prefer a voice that actually matches the language; otherwise the browser
  // reads Devanagari with an English voice, which is worse than silence.
  const voices = window.speechSynthesis.getVoices();
  const exact = voices.find((v) => v.lang?.toLowerCase() === utterance.lang.toLowerCase());
  const loose = voices.find((v) => v.lang?.toLowerCase().startsWith(language));
  if (exact || loose) utterance.voice = exact ?? loose;

  utterance.addEventListener('end', () => {
    currentUtterance = null;
    onEnd?.();
  });
  utterance.addEventListener('error', () => {
    currentUtterance = null;
    onEnd?.();
  });

  currentUtterance = utterance;
  window.speechSynthesis.speak(utterance);
  return true;
}

/** Stop any speech in progress. */
export function stop() {
  if (!isSupported()) return;
  window.speechSynthesis.cancel();
  currentUtterance = null;
}

export function isSpeaking() {
  return Boolean(currentUtterance);
}
