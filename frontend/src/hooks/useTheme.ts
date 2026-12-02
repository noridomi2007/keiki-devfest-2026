import { useCallback, useEffect, useState } from 'react';

export type ThemeMode = 'light' | 'dark';

const THEME_STORAGE_KEY = 'keiki_theme';
const LARGE_TEXT_STORAGE_KEY = 'keiki_large_text';

function readInitialTheme(): ThemeMode {
  if (typeof window === 'undefined') return 'light';
  try {
    const raw = window.localStorage.getItem(THEME_STORAGE_KEY);
    if (raw) {
      const parsed = JSON.parse(raw);
      if (parsed === 'dark' || parsed === 'light') return parsed;
    }
  } catch {
    // ignore storage errors
  }
  return 'light';
}

function readInitialLargeText(): boolean {
  if (typeof window === 'undefined') return false;
  try {
    const raw = window.localStorage.getItem(LARGE_TEXT_STORAGE_KEY);
    return raw ? JSON.parse(raw) === true : false;
  } catch {
    return false;
  }
}

export function useTheme() {
  const [theme, setTheme] = useState<ThemeMode>(readInitialTheme);
  const [largeText, setLargeText] = useState<boolean>(readInitialLargeText);

  useEffect(() => {
    document.documentElement.classList.toggle('dark', theme === 'dark');
    try {
      window.localStorage.setItem(THEME_STORAGE_KEY, JSON.stringify(theme));
    } catch {
      // ignore storage errors
    }
  }, [theme]);

  useEffect(() => {
    document.documentElement.classList.toggle('large-text-mode', largeText);
    try {
      window.localStorage.setItem(LARGE_TEXT_STORAGE_KEY, JSON.stringify(largeText));
    } catch {
      // ignore storage errors
    }
  }, [largeText]);

  const toggleTheme = useCallback(() => {
    setTheme((prev) => (prev === 'dark' ? 'light' : 'dark'));
  }, []);

  const toggleLargeText = useCallback(() => {
    setLargeText((prev) => !prev);
  }, []);

  return {
    theme,
    isDark: theme === 'dark',
    setTheme,
    toggleTheme,
    largeText,
    toggleLargeText,
  };
}
