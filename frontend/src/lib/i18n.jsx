import { createContext, useContext, useEffect, useState, useCallback } from 'react';
import en from '@/locales/en';
import tr from '@/locales/tr';

const dicts = { en, tr };
const STORAGE_KEY = 'lm_lang';
// Cihaz dil seçmediyse Ayarlar'daki varsayılan dil kullanılır
let fallback = 'en';

function stored() {
  try {
    const v = localStorage.getItem(STORAGE_KEY);
    return v === 'tr' || v === 'en' ? v : null;
  } catch {
    return null;
  }
}

export function getLang() {
  return stored() || fallback;
}

const LanguageContext = createContext({ t: (k) => k, lang: 'en', setLang: () => {} });

export function LanguageProvider({ children }) {
  const [lang, setLangState] = useState(getLang);

  useEffect(() => {
    document.documentElement.lang = lang;
  }, [lang]);

  useEffect(() => {
    if (stored()) return;
    fetch('/api/settings')
      .then((r) => (r.ok ? r.json() : null))
      .then((d) => {
        const l = d?.values?.language;
        if ((l === 'tr' || l === 'en') && !stored()) {
          fallback = l;
          setLangState(l);
        }
      })
      .catch(() => {});
  }, []);

  const setLang = useCallback((l) => {
    try {
      localStorage.setItem(STORAGE_KEY, l);
    } catch {
      /* ignore */
    }
    setLangState(l);
  }, []);

  const t = useCallback(
    (key, vars) => {
      let s = dicts[lang][key] ?? dicts.en[key] ?? key;
      if (vars) s = s.replace(/\{(\w+)\}/g, (m, k) => (k in vars ? vars[k] : m));
      return s;
    },
    [lang]
  );

  return <LanguageContext.Provider value={{ t, lang, setLang }}>{children}</LanguageContext.Provider>;
}

export function useT() {
  return useContext(LanguageContext);
}
