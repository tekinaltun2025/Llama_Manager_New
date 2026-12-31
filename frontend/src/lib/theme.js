// Tasarım seçimi: tarayıcı başına saklanır, <html data-theme> üzerinden CSS'e geçer (index.css, themes.css)
import { create } from 'zustand';

const STORAGE_KEY = 'lm_theme'; // index.html ilk boyamadan önce aynı anahtarı okur
export const THEMES = ['classic', 'daylight', 'control', 'glass'];
const DEFAULT_THEME = 'daylight'; // index.html'deki varsayılanla aynı

const current = document.documentElement.dataset.theme;

export const useTheme = create((set) => ({
  theme: THEMES.includes(current) ? current : DEFAULT_THEME,
  setTheme: (theme) => {
    document.documentElement.dataset.theme = theme;
    try {
      localStorage.setItem(STORAGE_KEY, theme);
    } catch {
      /* saklanamazsa yalnızca bu oturumda geçerli */
    }
    set({ theme });
  },
}));

// Bilinmeyen kayıt: CSS de varsayılana düşsün
document.documentElement.dataset.theme = useTheme.getState().theme;

// Ana sayfa göstergelerinin yerleşimi: tasarım gibi tarayıcı başına saklanır
const METRICS_KEY = 'lm_metrics';
export const METRICS = ['gauges', 'memory', 'history'];

function storedMetrics() {
  try {
    const v = localStorage.getItem(METRICS_KEY);
    if (METRICS.includes(v)) return v;
  } catch {
    /* depo kapalı */
  }
  return 'memory';
}

export const useMetrics = create((set) => ({
  metrics: storedMetrics(),
  setMetrics: (metrics) => {
    try {
      localStorage.setItem(METRICS_KEY, metrics);
    } catch {
      /* saklanamazsa yalnızca bu oturumda geçerli */
    }
    set({ metrics });
  },
}));
