import { useEffect, useState } from 'react';

let currentAudio: HTMLAudioElement | null = null;
let currentCancelResolver: (() => void) | null = null;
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
  if (currentCancelResolver) {
    const cancel = currentCancelResolver;
    currentCancelResolver = null;
    cancel();
  }
  if (typeof window !== 'undefined' && 'speechSynthesis' in window) {
    window.speechSynthesis.cancel();
  }
  if (activeSpeakingId !== null) {
    notifyListeners(null);
  }
}

async function resolveVietnameseVoice(): Promise<SpeechSynthesisVoice | undefined> {
  if (typeof window === 'undefined' || !('speechSynthesis' in window)) return undefined;
  const synth = window.speechSynthesis;
  const findVi = () => synth.getVoices().find((v) => v.lang.toLowerCase().startsWith('vi'));
  const immediate = findVi();
  if (immediate || synth.getVoices().length > 0) return immediate;
  if (typeof synth.addEventListener !== 'function') return undefined;

  return new Promise<SpeechSynthesisVoice | undefined>((resolve) => {
    let settled = false;
    const finish = () => {
      if (settled) return;
      settled = true;
      synth.removeEventListener('voiceschanged', onChanged);
      window.clearTimeout(timer);
      resolve(findVi());
    };
    const onChanged = () => finish();
    const timer = window.setTimeout(finish, 350);
    synth.addEventListener('voiceschanged', onChanged);
  });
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
    let settled = false;
    const done = (ok: boolean) => {
      if (settled) return;
      settled = true;
      if (currentCancelResolver === onCancel) currentCancelResolver = null;
      resolve(ok);
    };
    const onCancel = () => done(false);
    currentCancelResolver = onCancel;

    const audio = new Audio(url);
    currentAudio = audio;
    audio.playbackRate = 1.0;
    audio.onended = () => done(true);
    audio.onerror = () => done(false);
    audio.play().catch(() => done(false));
  });

  if (seq !== playbackSeq) return;
  currentAudio = null;

  // Fallback ONLY if native Vietnamese voice ('vi') is installed on OS — never use English voice!
  if (!playedOk && typeof window !== 'undefined' && 'speechSynthesis' in window) {
    const viVoice = await resolveVietnameseVoice();
    if (seq !== playbackSeq) return;
    if (viVoice) {
      await new Promise<void>((resolve) => {
        let settled = false;
        const done = () => {
          if (settled) return;
          settled = true;
          if (currentCancelResolver === onCancel) currentCancelResolver = null;
          resolve();
        };
        const onCancel = () => done();
        currentCancelResolver = onCancel;

        const u = new SpeechSynthesisUtterance(cleaned);
        u.voice = viVoice;
        u.lang = 'vi-VN';
        u.onend = () => done();
        u.onerror = () => done();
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
