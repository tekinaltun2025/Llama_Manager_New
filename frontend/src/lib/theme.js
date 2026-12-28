// Tasarım seçimi: tarayıcı başına saklanır, <html data-theme> üzerinden CSS'e geçer (index.css, themes.css)
import { create } from 'zustand';

const STORAGE_KEY = 'lm_theme'; // index.html ilk boyamadan önce aynı anahtarı okur
export const THEMES = ['classic', 'daylight', 'control', 'glass'];

const current = document.documentElement.dataset.theme;

export const useTheme = create((set) => ({
  theme: THEMES.includes(current) ? current : THEMES[0],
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

// Bilinmeyen kayıt: CSS de Klasik'e düşsün
document.documentElement.dataset.theme = useTheme.getState().theme;
