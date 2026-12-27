import axios from 'axios';
import { getLang } from '@/lib/i18n';

const api = axios.create({ baseURL: '/api' });
api.interceptors.request.use((config) => {
  config.headers['X-Lang'] = getLang();
  return config;
});
// Oturum düştüyse (uzak istemci) giriş ekranına dön
api.interceptors.response.use(undefined, (error) => {
  if (error.response?.status === 401 && !error.config?.url?.startsWith('/auth/')) {
    window.dispatchEvent(new Event('lm:unauthorized'));
  }
  return Promise.reject(error);
});

// Giriş API
export const authApi = {
  status: () => api.get('/auth/status'),
  login: (password) => api.post('/auth/login', { password }),
  logout: () => api.post('/auth/logout'),
};

// Models API
export const modelsApi = {
  list: () => api.get('/models/'),
  disk: () => api.get('/models/disk'),
  remove: (name) => api.delete(`/models/${encodeURIComponent(name)}`),
};

// Düzenlenebilir ayarlar
export const settingsApi = {
  get: () => api.get('/settings'),
  put: (values) => api.put('/settings', values),
};

// GGUF API (MODÜL A)
export const ggufApi = {
  listWithMeta: () => api.get('/gguf/models'),
  hfSearch: (query, authors, limit, sort, fits) =>
    api.post('/gguf/hf/search', { query, authors, limit, sort, fits }),
  hfRepoFiles: (modelId) => api.get(`/gguf/hf/repo/${encodeURIComponent(modelId)}`),
  startDownload: (modelId, filename, targetDir) =>
    api.post('/gguf/download', { model_id: modelId, filename, target_dir: targetDir }),
  listDownloads: () => api.get('/gguf/downloads'),
  pauseDownload: (downloadId) => api.post(`/gguf/downloads/${downloadId}/pause`),
  cancelDownload: (downloadId) => api.post(`/gguf/downloads/${downloadId}/cancel`),
  dismissDownload: (downloadId) => api.delete(`/gguf/downloads/${downloadId}`),
};

// Hardware API
export const hardwareApi = {
  metrics: () => api.get('/hardware/metrics'),
};

// Ana sayfa: anlık hız ve günlük token toplamları
export const usageApi = {
  get: () => api.get('/usage'),
};

// Çiftlik API
export const farmApi = {
  status: () => api.get('/farm/status'),
  start: (id) => api.post(`/farm/${id}/start`),
  stop: (id) => api.post(`/farm/${id}/stop`),
  setModel: (id, dosya) => api.post(`/farm/${id}/model`, { dosya }),
  npuModel: (model) => api.post('/farm/npu/model', { model }),
  preset: (ad) => api.post(`/farm/preset/${ad}`),
  runnerStop: (ad) => api.post(`/farm/runner/${encodeURIComponent(ad)}/stop`),
  log: (id) => api.get(`/farm/${id}/log`),
  // Deneme kutusu: ses/görsel dosyası ya da okunacak yazı (tts ses döndürür)
  tryFile: (id, file) => {
    const f = new FormData();
    f.append('file', file);
    return api.post(`/farm/${id}/try`, f);
  },
  tryText: (id, text) => {
    const f = new FormData();
    f.append('text', text);
    return api.post(`/farm/${id}/try`, f, { responseType: 'blob' });
  },
};

// Runner API (MODÜL B)
export const runnerApi = {
  // force: bellek denetimini atla ("Yine de başlat")
  loadModel: (model_name, params, force = false) => api.post('/runner/load', { model_name, params, force }),
  previewCommand: (model_name, params) =>
    api.post('/runner/preview', { model_name, params }),
  unload: (model_name) => api.post(`/runner/unload/${encodeURIComponent(model_name)}`),
  unloadModel: (model_name) => api.post(`/runner/unload/${encodeURIComponent(model_name)}`),
  listActive: () => api.get('/runner/active'),
  getLogs: (model_name, lines = 100) =>
    api.get(`/runner/logs/${encodeURIComponent(model_name)}`, { params: { lines } }),
  listPresets: () => api.get('/runner/presets'),
  savePreset: (name, { params }) =>
    api.post('/runner/presets', { name, params }),
  getPreset: (name) => api.get(`/runner/presets/${encodeURIComponent(name)}`),
  deletePreset: (name) => api.delete(`/runner/presets/${encodeURIComponent(name)}`),
};

// Chat API
export const chatApi = {
  // Şu an sohbet edilebilen modeller: Runner, çiftlik (llama-swap) ve NPU
  targets: () => api.get('/chat/targets'),
  // Çalışan modellere bağlanma bilgisi (base URL, model adı)
  connect: () => api.get('/chat/connect'),
  addresses: () => api.get('/chat/addresses'),
  chat: (model_name, prompt, params) =>
    api.post('/chat', { model_name, prompt, ...params }, { responseType: 'text' }),
};

// Studio API (MODÜL E)
export const studioApi = {
  methods: () => api.get('/studio/methods'),
  devices: () => api.get('/studio/devices'),
  quantize: (model_path, output_name, method, opts = {}) =>
    api.post('/studio/quantize', { model_path, output_name, method, ...opts }),
  bench: (model_path, n_threads = 8, n_prompt = 128, n_gen = 128, n_gpu_layers = 99, repetitions = 1) =>
    api.post('/studio/bench', { model_path, n_threads, n_prompt, n_gen, n_gpu_layers, repetitions }),
  jobs: () => api.get('/studio/jobs'),
  job: (id, lines = 200) => api.get(`/studio/jobs/${id}`, { params: { lines } }),
  cancelJob: (id) => api.post(`/studio/jobs/${id}/cancel`),
};

// Arena API (MODÜL C)
export const arenaApi = {
  compare: (payload) => api.post('/arena/compare', payload),
  similarity: (text_a, text_b) => api.get('/arena/similarity', { params: { text_a, text_b } }),
};

export default api;
