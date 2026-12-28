import { useCallback, useEffect, useRef, useState } from 'react';
import type { LeftPanelMode, PaletteId, RightPanelMode } from '../../types/vault';

export function useWorkspacePreferences() {
  const [theme, setThemeState] = useState<'dark' | 'light'>(() => {
    try {
      const saved = window.localStorage.getItem('stratum.theme');
      if (saved === 'dark' || saved === 'light') return saved;
    } catch {
      // ignore storage failure
    }
    return 'dark';
  });
  const hasSavedThemeRef = useRef<boolean>((() => {
    try {
      const saved = window.localStorage.getItem('stratum.theme');
      return saved === 'dark' || saved === 'light';
    } catch {
      return false;
    }
  })());
  const setTheme = useCallback((t: 'dark' | 'light') => {
    hasSavedThemeRef.current = true;
    setThemeState(t);
    try {
      window.localStorage.setItem('stratum.theme', t);
    } catch {
      // ignore storage failure
    }
  }, []);

  const [palette, setPaletteState] = useState<PaletteId>(() => {
    try {
      const saved = window.localStorage.getItem('stratum.palette');
      if (saved === 'terra-amber' || saved === 'slate-violet' || saved === 'sage-pine' || saved === 'nord-cyan') {
        return saved;
      }
    } catch {
      // ignore storage failure
    }
    return 'terra-amber';
  });
  const setPalette = useCallback((p: PaletteId) => {
    setPaletteState(p);
    try {
      window.localStorage.setItem('stratum.palette', p);
    } catch {
      // ignore storage failure
    }
  }, []);

  const [readableLineLength, setReadableLineLengthState] = useState<boolean>(() => {
    try {
      const saved = window.localStorage.getItem('stratum.readableLineLength');
      if (saved === '1' || saved === '0') return saved === '1';
    } catch {
      // ignore storage failure
    }
    return true;
  });
  const hasSavedReadableRef = useRef<boolean>((() => {
    try {
      const saved = window.localStorage.getItem('stratum.readableLineLength');
      return saved === '1' || saved === '0';
    } catch {
      return false;
    }
  })());
  const setReadableLineLength = useCallback((v: boolean) => {
    hasSavedReadableRef.current = true;
    setReadableLineLengthState(v);
    try {
      window.localStorage.setItem('stratum.readableLineLength', v ? '1' : '0');
    } catch {
      // ignore storage failure
    }
  }, []);

  const [includePast, setIncludePastState] = useState<boolean>(() => {
    try {
      const saved = window.localStorage.getItem('stratum.includePast');
      if (saved === '1' || saved === '0') return saved === '1';
    } catch {
      // ignore storage failure
    }
    return false;
  });
  const setIncludePast = useCallback((v: boolean) => {
    setIncludePastState(v);
    try {
      window.localStorage.setItem('stratum.includePast', v ? '1' : '0');
    } catch {
      // ignore storage failure
    }
  }, []);

  const [leftOpen, setLeftOpen] = useState(true);
  const [leftMode, setLeftMode] = useState<LeftPanelMode>('explorer');
  const [leftWidth, setLeftWidth] = useState(268);
  const [rightOpen, setRightOpen] = useState(true);
  const [rightMode, setRightMode] = useState<RightPanelMode>('backlinks');
  const [rightWidth, setRightWidth] = useState(296);

  useEffect(() => {
    document.documentElement.dataset.theme = theme;
  }, [theme]);

  useEffect(() => {
    document.documentElement.dataset.palette = palette;
  }, [palette]);

  return {
    theme,
    setTheme,
    setThemeState,
    hasSavedThemeRef,
    palette,
    setPalette,
    readableLineLength,
    setReadableLineLength,
    setReadableLineLengthState,
    hasSavedReadableRef,
    includePast,
    setIncludePast,
    leftOpen,
    setLeftOpen,
    leftMode,
    setLeftMode,
    leftWidth,
    setLeftWidth,
    rightOpen,
    setRightOpen,
    rightMode,
    setRightMode,
    rightWidth,
    setRightWidth,
  };
}
