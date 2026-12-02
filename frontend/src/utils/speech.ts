import { useEffect, useState } from 'react';

let currentAudio: HTMLAudioElement | null = null;
let activeSpeakingId: string | null = null;
let playbackSeq = 0;

type SpeakingListener = (speakingId: string | null) => void;
const listeners = new Set<SpeakingListener>();

function notifyListeners(nextId: string | null): void {
  activeSpeakingId = nextId;
  listeners.forEach((cb) => {
    try {
      cb(nextId);
    } catch {
      // ignore subscriber errors
    }
  });
}

export function getActiveSpeakingId(): string | null {
  return activeSpeakingId;
}

export function isSpeakingVietnamese(id?: string): boolean {
  if (!activeSpeakingId) return false;
  return id ? activeSpeakingId === id : true;
}

export function subscribeSpeakingState(cb: SpeakingListener): () => void {
  listeners.add(cb);
  return () => {
    listeners.delete(cb);
  };
}

/** React hook returning the currently speaking control ID (or null when silent). */
export function useSpeakingId(): string | null {
  const [speakingId, setSpeakingId] = useState<string | null>(activeSpeakingId);
  useEffect(() => subscribeSpeakingState(setSpeakingId), []);
  return speakingId;
}

export function stopSpeakingVietnamese(): void {
  playbackSeq += 1;
  if (currentAudio) {
    currentAudio.onended = null;
    currentAudio.onerror = null;
    currentAudio.pause();
    currentAudio.src = '';
    currentAudio = null;
  }
  if (typeof window !== 'undefined' && 'speechSynthesis' in window) {
    window.speechSynthesis.cancel();
  }
  if (activeSpeakingId !== null) {
    notifyListeners(null);
  }
}

export async function speakVietnamese(text: string, controlId = 'global'): Promise<void> {
  const cleaned = (text || '').replace(/\s+/g, ' ').trim().slice(0, 480);
  if (!cleaned) return;

  stopSpeakingVietnamese();
  const seq = playbackSeq;
  notifyListeners(controlId);

  // Single-stream MP3 request inside user gesture tick — avoids iOS Safari multi-chunk autoplay blocks
  const url = `/api/tts?text=${encodeURIComponent(cleaned)}`;
  const playedOk = await new Promise<boolean>((resolve) => {
    const audio = new Audio(url);
    currentAudio = audio;
    audio.playbackRate = 1.0;
    audio.onended = () => resolve(true);
    audio.onerror = () => resolve(false);
    audio.play().catch(() => resolve(false));
  });

  if (seq !== playbackSeq) return;
  currentAudio = null;

  // Fallback ONLY if native Vietnamese voice ('vi') is installed on OS — never use English voice!
  if (!playedOk && typeof window !== 'undefined' && 'speechSynthesis' in window) {
    const voices = window.speechSynthesis.getVoices();
    const viVoice = voices.find((v) => v.lang.toLowerCase().startsWith('vi'));
    if (viVoice) {
      await new Promise<void>((resolve) => {
        const u = new SpeechSynthesisUtterance(cleaned);
        u.voice = viVoice;
        u.lang = 'vi-VN';
        u.onend = () => resolve();
        u.onerror = () => resolve();
        window.speechSynthesis.speak(u);
      });
    }
  }

  if (seq === playbackSeq) {
    notifyListeners(null);
  }
}

/** Toggle playback: stops immediately if this control is already speaking, otherwise starts speaking. */
export async function toggleSpeakVietnamese(text: string, controlId: string): Promise<void> {
  if (activeSpeakingId === controlId) {
    stopSpeakingVietnamese();
    return;
  }
  await speakVietnamese(text, controlId);
}
