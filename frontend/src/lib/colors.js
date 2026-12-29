// Renk modele bağlı ve sabittir: bellek çubuğu, model listesi ve grafikler aynı işlevi kullanır
// (değerler tasarıma göre CSS'te: --series-*)
const PALET = [1, 2, 3, 4, 5, 6, 7].map((n) => `var(--series-${n})`);
const SABIT = ['standart', 'Fast', 'flash-next', 'ocr'];
const NPU = PALET[4]; // NPU modeli grafikte yok: rengi Runner modelleriyle ortak

export function colorFor(id) {
  if (id === 'system') return 'var(--series-system)'; // açık mavi: Main modelin mavisiyle karışmasın
  if (id === 'free') return 'hsl(var(--secondary))';
  if (id === 'stt') return 'var(--series-stt)'; // token üretmeyen servisler grafikte yok: gri tonlar
  if (id === 'tts' || id === 'tts-hizli') return 'var(--series-tts)';
  if (id === 'npu') return NPU;
  if (id === 'vllm') return PALET[5];
  const i = SABIT.indexOf(id);
  if (i >= 0) return PALET[i];
  const hash = [...String(id)].reduce((h, c) => (h * 31 + c.charCodeAt(0)) >>> 0, 0);
  return PALET[SABIT.length + (hash % (PALET.length - SABIT.length))];
}
