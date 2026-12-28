import React, { createContext, useCallback, useContext, useEffect, useMemo, useState } from 'react';
import { setDesktopLocale } from '../api/desktop';

export type Locale = 'ko' | 'en';

const STORAGE_KEY = 'stratum:lang';

export function detectInitialLocale(): Locale {
  if (typeof window !== 'undefined') {
    try {
      const saved = window.localStorage.getItem(STORAGE_KEY);
      if (saved === 'ko' || saved === 'en') return saved;
    } catch {
      // ignore storage errors
    }
    const navLang = (window.navigator?.language || '').toLowerCase();
    if (navLang && !navLang.startsWith('ko')) {
      return 'en';
    }
  }
  return 'ko';
}

export interface I18nContextValue {
  locale: Locale;
  setLocale: (next: Locale) => void;
  toggleLocale: () => void;
  tx: (ko: string, en: string) => string;
}

const I18nContext = createContext<I18nContextValue>({
  locale: 'ko',
  setLocale: () => undefined,
  toggleLocale: () => undefined,
  tx: (ko: string) => ko,
});

export function I18nProvider({ children }: { children: React.ReactNode }) {
  const [locale, setLocaleState] = useState<Locale>(() => detectInitialLocale());

  const setLocale = useCallback((next: Locale) => {
    setLocaleState(next);
    try {
      window.localStorage.setItem(STORAGE_KEY, next);
    } catch {
      // ignore storage errors
    }
  }, []);

  const toggleLocale = useCallback(() => {
    setLocaleState((prev) => {
      const next: Locale = prev === 'ko' ? 'en' : 'ko';
      try {
        window.localStorage.setItem(STORAGE_KEY, next);
      } catch {
        // ignore storage errors
      }
      return next;
    });
  }, []);

  useEffect(() => {
    if (typeof document !== 'undefined') {
      document.documentElement.lang = locale;
    }
    void setDesktopLocale(locale);
  }, [locale]);

  const tx = useCallback((ko: string, en: string) => (locale === 'en' ? en : ko), [locale]);

  const value = useMemo<I18nContextValue>(
    () => ({ locale, setLocale, toggleLocale, tx }),
    [locale, setLocale, toggleLocale, tx]
  );

  return <I18nContext.Provider value={value}>{children}</I18nContext.Provider>;
}

export function useI18n(): I18nContextValue {
  return useContext(I18nContext);
}
