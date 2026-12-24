// Renk modele bağlı ve sabittir: bellek çubuğu, model listesi ve grafikler aynı işlevi kullanır
const PALET = ['#338ced', '#e76624', '#00a888', '#d28e05', '#e24d8b', '#0aac23', '#9887ef'];
const SABIT = ['qwen4', 'qwen4-gufo', 'flash-next', 'ocr'];
const NPU = PALET[4]; // NPU modeli grafikte yok: rengi Runner modelleriyle ortak

export function colorFor(id) {
  if (id === 'system') return '#7dd3fc'; // açık mavi: Main modelin mavisiyle karışmasın
  if (id === 'free') return 'hsl(var(--secondary))';
  if (id === 'stt') return '#94a3b8'; // token üretmeyen servisler grafikte yok: gri tonlar
  if (id === 'tts' || id === 'tts-hizli') return '#cbd5e1';
  if (id === 'npu') return NPU;
  const i = SABIT.indexOf(id);
  if (i >= 0) return PALET[i];
  const hash = [...String(id)].reduce((h, c) => (h * 31 + c.charCodeAt(0)) >>> 0, 0);
  return PALET[SABIT.length + (hash % (PALET.length - SABIT.length))];
}
