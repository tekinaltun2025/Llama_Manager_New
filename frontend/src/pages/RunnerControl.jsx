import { useState, useEffect } from 'react';
import { diskIcon, formatBytes, gibToGb } from '../lib/utils';
import {
  Play,
  Square,
  RefreshCw,
  Save,
  Trash2,
  Code,
  Loader2,
  X,
} from 'lucide-react';
import { useModelStore } from '@/store';
import { useT } from '@/lib/i18n';
import {
  runnerApi,
  modelsApi,
  ggufApi,
  settingsApi,
} from '@/lib/api';
import ConnectButton from '@/components/ConnectButton';

const SAMPLING_PRESETS = [
  { name: 'Default', label: 'rc.samp.Default', params: { temperature: 0.8, top_k: 40, top_p: 0.95, repeat_penalty: 1.1 } },
  { name: 'Creative', label: 'rc.samp.Creative', params: { temperature: 1.2, top_k: 0, top_p: 0.9, repeat_penalty: 1.05 } },
  { name: 'Precise', label: 'rc.samp.Precise', params: { temperature: 0.3, top_k: 10, top_p: 0.8, repeat_penalty: 1.2 } },
  { name: 'Code', label: 'rc.samp.Code', params: { temperature: 0.6, top_k: 40, top_p: 0.95, repeat_penalty: 1.1 } },
];

function SliderRow({ label, value, onChange, min, max, step, unit = '' }) {
  return (
    <div className="space-y-1">
      <div className="flex justify-between text-sm">
        <span className="text-muted-foreground">{label}</span>
        <span className="font-mono text-xs">{value}{unit}</span>
      </div>
      <input
        type="range"
        min={min}
        max={max}
        step={step}
        value={value}
        onChange={(e) => onChange(parseInt(e.target.value))}
        className="w-full h-2 bg-secondary rounded-lg appearance-none cursor-pointer accent-primary"
      />
    </div>
  );
}

export default function RunnerControl() {
  const { t } = useT();
  const stLabel = (s) => (['running', 'loading', 'error', 'stopped'].includes(s) ? t('rc.st.' + s) : s);
  const { availableModels, setAvailableModels, activeProcesses, setActiveProcesses } = useModelStore();
  const [loadingModels, setLoadingModels] = useState(false);
  const [selectedModel, setSelectedModel] = useState(null);
  const [showPreview, setShowPreview] = useState(false);
  const [previewCommand, setPreviewCommand] = useState({ command: [], command_string: '' });
  const [previewLoading, setPreviewLoading] = useState(false);
  const [presets, setPresets] = useState([]);
  const [newPresetName, setNewPresetName] = useState('');
  const [savingPreset, setSavingPreset] = useState(false);

  // Params state
  const [params, setParams] = useState({
    n_ctx: 4096,
    n_gpu_layers: 99,
    n_threads: 8,
    n_batch: 512,
    n_parallel: 1,
    flash_attn: false,
    no_mmap: true,
    mlock: false,
    cont_batching: false,
    verbose: false,
    temperature: 0.8,
    top_k: 40,
    top_p: 0.95,
    min_p: 0.0,
    repeat_penalty: 1.1,
    repeat_last_n: 64,
    presence_penalty: 0.0,
    frequency_penalty: 0.0,
    mirostat: 0,
    mirostat_tau: 5.0,
    mirostat_eta: 0.1,
    seed: -1,
    stop: [],
    lora_adapter: '',
    mmproj: '',
    jinja: true,
  });

  useEffect(() => {
    loadAvailableModels();
    loadPresets();
    // Ayarlar'daki varsayılan bağlam ve GPU katmanı
    settingsApi
      .get()
      .then(({ data }) =>
        setParams((p) => ({ ...p, n_ctx: data.values.runner_default_ctx, n_gpu_layers: data.values.runner_default_gpu_layers }))
      )
      .catch(() => {});
  }, []);

  // Başlatmadan önce bellek tahmini: model ya da bağlam değişince
  const [estimate, setEstimate] = useState(null); // {need_gb, free_gb, margin_gb, fits} | {error}
  useEffect(() => {
    setEstimate(null);
    if (!selectedModel) return;
    let stale = false;
    const timer = setTimeout(() => {
      runnerApi
        .estimate({
          model_path: selectedModel.path,
          n_ctx: params.n_ctx,
          mmproj_path: params.mmproj || undefined,
          n_parallel: params.n_parallel,
          type_k: params.type_k || undefined,
          type_v: params.type_v || undefined,
        })
        .then((r) => !stale && setEstimate(r.data))
        .catch(() => !stale && setEstimate({ error: true }));
    }, 400);
    return () => {
      stale = true;
      clearTimeout(timer);
    };
  }, [selectedModel?.path, params.n_ctx, params.mmproj, params.n_parallel, params.type_k, params.type_v]);

  const estimateLine = estimate && (
    <p className={`mb-3 text-sm ${estimate.fits === false ? 'text-destructive' : 'text-muted-foreground'}`}>
      {estimate.error
        ? t('rc.estimateErr')
        : t('rc.estimate', { need: gibToGb(estimate.need_gb), free: gibToGb(estimate.free_gb), margin: gibToGb(estimate.margin_gb) })}
      {estimate.fits === false && ` ${t('rc.noFit')}`}
    </p>
  );

  const loadAvailableModels = async () => {
    setLoadingModels(true);
    try {
      const res = await ggufApi.listWithMeta();
      setAvailableModels(res.data);
    } catch (e) {
      console.error('Failed to load models:', e);
    } finally {
      setLoadingModels(false);
    }
  };

  const loadPresets = async () => {
    try {
      setPresets((await runnerApi.listPresets()).data);
    } catch (e) {
      console.error('Failed to load presets:', e);
    }
  };

  const isModelLoaded = (modelName) =>
    activeProcesses.some((p) => p.model_path.endsWith(modelName));

  const handleParamChange = (key, value) => {
    setParams((prev) => ({ ...prev, [key]: value }));
  };

  const handleToggle = (key) => {
    setParams((prev) => ({ ...prev, [key]: !prev[key] }));
  };

  const handleApplySamplingPreset = (preset) => {
    setParams((prev) => ({ ...prev, ...preset.params }));
  };

  const handleGeneratePreview = async () => {
    if (!selectedModel) return;
    setPreviewLoading(true);
    try {
      const res = await runnerApi.previewCommand(selectedModel.name, params);
      setPreviewCommand(res.data);
      setShowPreview(true);
    } catch (e) {
      alert(t('rc.previewFailed', { msg: e.response?.data?.detail || e.message }));
    } finally {
      setPreviewLoading(false);
    }
  };

  const handleLoadModel = async (force = false) => {
    if (!selectedModel) return;
    try {
      const res = await runnerApi.loadModel(selectedModel.name, params, force);
      setActiveProcesses([...activeProcesses, res.data]);
      setSelectedModel(null);
    } catch (e) {
      const msg = e.response?.data?.detail || e.message;
      // 409: bellek yetmiyor; kullanıcı onaylarsa denetimi atlayarak yeniden dene
      if (e.response?.status === 409 && !force && window.confirm(t('rc.memConfirm', { msg }))) return handleLoadModel(true);
      alert(t('rc.loadFailed', { msg }));
    }
  };

  const handleUnload = async (name) => {
    // kaydın kendi adı: aynı modelin ikinci kopyası "m.gguf :9002" gibi listelenir
    try {
      await runnerApi.unloadModel(name);
      setActiveProcesses(activeProcesses.filter((p) => p.model_name !== name));
    } catch (e) {
      alert(t('rc.unloadFailed', { msg: e.response?.data?.detail || e.message }));
    }
  };

  const handleSavePreset = async () => {
    if (!newPresetName.trim()) return;
    setSavingPreset(true);
    try {
      await runnerApi.savePreset(newPresetName.trim(), { params });
      setNewPresetName('');
      loadPresets(); // aynı adla kayıt eskisinin üzerine yazar: listeyi sunucudan al
    } catch (e) {
      alert(t('rc.savePresetFailed', { msg: e.response?.data?.detail || e.message }));
    } finally {
      setSavingPreset(false);
    }
  };

  // Ön ayarı forma uygula; başlatma "Başlat" düğmesiyle yapılır
  const handleApplyPreset = (preset) => {
    setParams((prev) => ({ ...prev, ...preset.params }));
  };

  const handleDeletePreset = async (name) => {
    if (!window.confirm(t('rc.deleteConfirm', { name }))) return;
    try {
      await runnerApi.deletePreset(name);
      setPresets(presets.filter((p) => p.name !== name));
    } catch (e) {
      alert(t('rc.deleteFailed'));
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4">
        <div>
          <h2 className="text-3xl font-bold">{t('rc.title')}</h2>
          <p className="text-muted-foreground">
            {t('rc.intro')}
          </p>
        </div>
        <div className="flex gap-2">
          <button
            onClick={loadAvailableModels}
            className="flex items-center gap-2 px-4 py-2 border rounded-md text-sm hover:bg-secondary"
          >
            <RefreshCw className="h-4 w-4" /> {t('common.refresh')}
          </button>
        </div>
      </div>

      {/* Active processes */}
      <section className="border rounded-lg p-5 bg-card">
        <div className="flex items-center justify-between mb-4">
          <h3 className="font-semibold">{t('rc.activeProcesses')}</h3>
          <span className="text-xs text-muted-foreground">{t('gh.active', { n: activeProcesses.length })}</span>
        </div>
        {activeProcesses.length === 0 ? (
          <p className="text-muted-foreground text-center py-6">{t('rc.noProcess')}</p>
        ) : (
          <div className="space-y-3">
            {activeProcesses.map((proc) => (
              <div key={proc.pid} className="proc-row border p-4 rounded-lg bg-card flex justify-between items-center">
                <div>
                  <h3 className="font-bold truncate">{proc.model_name}</h3>
                  <p className="text-sm text-muted-foreground">
                    PID: {proc.pid} | Port: {proc.port} |{' '}
                    <span className={`font-semibold ${proc.status === 'running' ? 'text-live' : proc.status === 'loading' ? 'text-caution' : 'text-danger'}`}>
                      {stLabel(proc.status)}
                    </span>
                  </p>
                  <div className="text-xs text-muted-foreground mt-1">
                    {proc.params.n_ctx} ctx • {proc.params.n_gpu_layers} GPU layers
                  </div>
                </div>
                <div className="flex gap-2">
                  {proc.status === 'running' && <ConnectButton source="runner" model={proc.model_name} />}
                  <button
                    onClick={() => handleUnload(proc.model_name)}
                    className="px-3 py-1.5 border border-destructive text-destructive rounded-md text-sm hover:bg-destructive/10"
                  >
                    <Square className="h-3 w-3 mr-1" /> {t('common.stop')}
                  </button>
                </div>
              </div>
            ))}
          </div>
        )}
      </section>

      {/* Top: Model selection + quick params */}
      <div className="grid grid-cols-1 lg:grid-cols-12 gap-6">
        {/* Left column: Model list + presets */}
        <div className="lg:col-span-4 space-y-6">
          <section className="border rounded-lg p-5 bg-card">
            <h3 className="font-semibold mb-4">{t('rc.localModels')}</h3>
            {loadingModels ? (
              <div className="flex items-center justify-center py-4">
                <Loader2 className="h-5 w-5 animate-spin" />
              </div>
            ) : availableModels.length === 0 ? (
              <p className="text-xs text-muted-foreground text-center py-4">{t('rc.noGguf')}</p>
            ) : (
              <div className="space-y-2">
                {availableModels.map((m) => (
                  <div
                    key={m.name}
                    onClick={() => setSelectedModel(m)}
                    className={`cursor-pointer p-3 rounded-md border transition-colors ${
                      selectedModel?.name === m.name
                        ? 'bg-primary/10 border-primary'
                        : 'bg-secondary hover:bg-secondary/50'
                    }`}
                  >
                    <div className="flex justify-between items-start mb-1">
                      <span className="font-medium truncate">
                        <span title={t(m.harici ? 'disk.external' : 'disk.local')}>{diskIcon(m.harici)}</span> {m.name}
                      </span>
                      <span className="text-xs text-muted-foreground">
                        {m.metadata?.file_type || '—'}
                      </span>
                    </div>
                    <div className="text-xs text-muted-foreground mt-1">
                      {/* Meta veri okunamıyorsa "?" basmak yerine hiç yazmayız */}
                      {m.metadata?.block_count
                        ? t('rc.layers', { n: m.metadata.block_count })
                        : null}
                      {m.metadata?.block_count && m.metadata?.context_length ? ' • ' : ''}
                      {m.metadata?.context_length ? `${m.metadata.context_length} ctx` : null}
                      {!m.metadata?.block_count && !m.metadata?.context_length
                        ? formatBytes(m.size_bytes || 0)
                        : ''}
                    </div>
                    {isModelLoaded(m.name) && (
                      <span className="text-xs text-success mt-1 flex items-center gap-1">
                        <Play className="h-3 w-3" /> {t('rc.loadedTag')}
                      </span>
                    )}
                  </div>
                ))}
              </div>
            )}
          </section>

          <section className="border rounded-lg p-5 bg-card">
            <h3 className="font-semibold mb-4">{t('rc.presets')}</h3>
            <div className="space-y-2 mb-4">
              {presets.length === 0 ? (
                <p className="text-xs text-muted-foreground">{t('rc.noPresets')}</p>
              ) : (
                presets.map((p) => (
                  <div key={p.name} className="flex items-center justify-between p-2 bg-secondary rounded text-sm">
                    <span onClick={() => handleApplyPreset(p)} title={t('rc.applyPreset')} className="cursor-pointer truncate">
                      {p.name}
                      <span className="block text-xs text-muted-foreground">
                        {p.params?.n_ctx} ctx • {p.params?.n_gpu_layers} GPU • temp {p.params?.temperature}
                      </span>
                    </span>
                    <button
                      onClick={(e) => { e.stopPropagation(); handleDeletePreset(p.name); }}
                      className="text-xs text-destructive hover:bg-destructive/10 px-1.5 py-0.5 rounded"
                    >
                      <Trash2 className="h-3 w-3" />
                    </button>
                  </div>
                ))
              )}
            </div>
            <div className="space-y-2">
              <input
                type="text"
                placeholder={t('rc.presetName')}
                value={newPresetName}
                onChange={(e) => setNewPresetName(e.target.value)}
                className="w-full px-3 py-2 border rounded-md text-sm bg-input focus:outline-none focus:ring-2 focus:ring-primary"
              />
              <button
                onClick={handleSavePreset}
                disabled={savingPreset || !newPresetName.trim()}
                className="w-full px-4 py-2 border rounded-md text-sm bg-primary text-primary-foreground disabled:opacity-50"
              >
                {savingPreset ? <Loader2 className="h-4 w-4 animate-spin" /> : <Save className="h-4 w-4 mr-2" />}{t('rc.save')}
              </button>
            </div>
          </section>
        </div>

        {/* Right column: Parameters + Action */}
        <div className="lg:col-span-8 space-y-6">
          {/* Config panels */}
          <div className="grid grid-cols-1 md:grid-cols-2 gap-4">
            <section className="border rounded-lg p-5 bg-card col-span-1 md:col-span-2">
              <div className="flex items-center justify-between mb-4">
                <h3 className="font-semibold">{t('rc.launchFlags')}</h3>
                <button
                  onClick={handleGeneratePreview}
                  disabled={previewLoading || !selectedModel}
                  className="flex items-center gap-1 px-3 py-1.5 border rounded-md text-xs text-primary hover:bg-primary/10 disabled:opacity-50"
                >
                  <Code className="h-3 w-3" /> {t('rc.cmdPreview')}
                </button>
              </div>
              <div className="grid grid-cols-2 md:grid-cols-4 gap-4">
                <SliderRow
                  label={t('rc.ctx')}
                  value={params.n_ctx}
                  onChange={v => handleParamChange('n_ctx', v)}
                  min={512}
                  max={131072}
                  step={512}
                />
                <SliderRow
                  label={t('rc.gpuLayers')}
                  value={params.n_gpu_layers}
                  onChange={v => handleParamChange('n_gpu_layers', v)}
                  min={0}
                  max={99}
                  step={1}
                />
                <SliderRow
                  label={t('rc.threads')}
                  value={params.n_threads}
                  onChange={v => handleParamChange('n_threads', v)}
                  min={1}
                  max={64}
                  step={1}
                />
                <SliderRow
                  label={t('rc.batch')}
                  value={params.n_batch}
                  onChange={v => handleParamChange('n_batch', v)}
                  min={64}
                  max={2048}
                  step={64}
                />
                <div className="flex items-center justify-between">
                  <label className="text-sm font-medium">Flash Attention</label>
                  <input
                    type="checkbox"
                    checked={params.flash_attn}
                    onChange={() => handleToggle('flash_attn')}
                    className="rounded border-primary"
                  />
                </div>
                <div className="flex items-center justify-between">
                  <label className="text-sm font-medium">No MMap</label>
                  <input
                    type="checkbox"
                    checked={params.no_mmap}
                    onChange={() => handleToggle('no_mmap')}
                    className="rounded border-primary"
                  />
                </div>
                <div className="flex items-center justify-between">
                  <label className="text-sm font-medium">Mlock</label>
                  <input
                    type="checkbox"
                    checked={params.mlock}
                    onChange={() => handleToggle('mlock')}
                    className="rounded border-primary"
                  />
                </div>
                <div className="flex items-center justify-between">
                  <label className="text-sm font-medium">Cont. Batching</label>
                  <input
                    type="checkbox"
                    checked={params.cont_batching}
                    onChange={() => handleToggle('cont_batching')}
                    className="rounded border-primary"
                  />
                </div>
              </div>
            </section>

            <section className="border rounded-lg p-5 bg-card col-span-1 md:col-span-2">
              <h3 className="font-semibold mb-4">{t('rc.sampling')}</h3>
              <div className="flex gap-2 mb-4">
                {SAMPLING_PRESETS.map((p) => (
                  <button
                    key={p.name}
                    onClick={() => handleApplySamplingPreset(p)}
                    className="px-3 py-1.5 border rounded-md text-xs text-muted-foreground hover:bg-primary/10 hover:text-primary"
                  >
                    {t(p.label)}
                  </button>
                ))}
              </div>
              <div className="grid grid-cols-2 gap-4">
                <SliderRow
                  label="Temperature"
                  value={Math.round(params.temperature * 100)}
                  onChange={v => handleParamChange('temperature', v / 100)}
                  min={0}
                  max={200}
                  step={1}
                  unit=""
                />
                <SliderRow
                  label="Top K"
                  value={params.top_k}
                  onChange={v => handleParamChange('top_k', v)}
                  min={0}
                  max={100}
                  step={1}
                />
                <SliderRow
                  label="Top P"
                  value={Math.round(params.top_p * 100)}
                  onChange={v => handleParamChange('top_p', v / 100)}
                  min={0}
                  max={100}
                  step={1}
                />
                <SliderRow
                  label="Min P"
                  value={Math.round(params.min_p * 1000)}
                  onChange={v => handleParamChange('min_p', v / 1000)}
                  min={0}
                  max={1000}
                  step={1}
                  unit=""
                />
                <SliderRow
                  label="Repeat Penalty"
                  value={Math.round(params.repeat_penalty * 100)}
                  onChange={v => handleParamChange('repeat_penalty', v / 100)}
                  min={50}
                  max={200}
                  step={1}
                  unit=""
                />
                <SliderRow
                  label="Repeat Last N"
                  value={params.repeat_last_n}
                  onChange={v => handleParamChange('repeat_last_n', v)}
                  min={0}
                  max={256}
                  step={1}
                />
                <div className="flex items-center justify-between">
                  <label className="text-sm font-medium">Verbose</label>
                  <input
                    type="checkbox"
                    checked={params.verbose}
                    onChange={() => handleToggle('verbose')}
                    className="rounded border-primary"
                  />
                </div>
                <div className="flex items-center justify-between">
                  <label className="text-sm font-medium">Mirostat</label>
                  <input
                    type="checkbox"
                    checked={params.mirostat > 0}
                    onChange={() => handleParamChange('mirostat', params.mirostat > 0 ? 0 : 1)}
                    className="rounded border-primary"
                  />
                </div>
              </div>
              <div className="mt-4 space-y-2">
                <label className="text-xs text-muted-foreground block mb-1">{t('rc.stopSeqs')}</label>
                <input
                  type="text"
                  value={params.stop.join(',')}
                  onChange={(e) =>
                    handleParamChange('stop', e.target.value.split(',').map(s => s.trim()).filter(Boolean))
                  }
                  placeholder={t('rc.stopPlaceholder')}
                  className="w-full px-3 py-2 border rounded-md text-sm bg-input focus:outline-none focus:ring-2 focus:ring-primary"
                />
              </div>
            </section>
          </div>

          {/* Action button */}
          <div className="border rounded-lg p-6 bg-card">
            <div className="flex items-center justify-between mb-4">
              <h3 className="font-semibold">{t('rc.startModel')}</h3>
              {selectedModel && (
                <span className="text-xs text-muted-foreground">
                  {t('rc.bytes', { name: selectedModel.name, n: selectedModel.size_bytes })}
                </span>
              )}
            </div>
            {estimateLine}
            {!selectedModel ? (
              <p className="text-muted-foreground text-center py-6">{t('rc.pickAbove')}</p>
            ) : (
              <button
                onClick={() => handleLoadModel()}
                disabled={isModelLoaded(selectedModel.name)}
                className="w-full px-6 py-3 border rounded-md text-lg font-medium bg-primary text-primary-foreground disabled:opacity-50 disabled:cursor-not-allowed"
              >
                {isModelLoaded(selectedModel.name) ? (
                  t('rc.alreadyLoaded')
                ) : (
                  <span className="inline-flex items-center justify-center">
                    <Play className="h-4 w-4 mr-2" /> {t('common.start')}
                  </span>
                )}
              </button>
            )}
          </div>
        </div>
      </div>

      {/* Command preview modal */}
      {showPreview && (
        <div className="fixed inset-0 bg-black/50 z-50 flex items-center justify-center p-4">
          <div className="bg-card border rounded-lg p-6 max-w-2xl w-full max-h-[80vh] overflow-y-auto">
            <div className="flex items-center justify-between mb-4">
              <h3 className="font-bold">{t('rc.cmdPreview')}</h3>
              <button
                onClick={() => setShowPreview(false)}
                className="p-1 hover:bg-accent rounded"
              >
                <X className="h-5 w-5" />
              </button>
            </div>
            <div className="mb-4 text-muted-foreground text-sm">
              {t('rc.willSend')}
            </div>
            <div className="bg-muted p-4 rounded font-mono text-xs overflow-x-auto mb-4 border">
              {previewCommand.command_string}
            </div>
            {estimateLine}
            <div className="flex justify-end">
              <button
                onClick={() => setShowPreview(false)}
                className="px-4 py-2 border rounded-md text-sm"
              >
                {t('common.close')}
              </button>
              <button
                onClick={() => handleLoadModel()}
                disabled={isModelLoaded(selectedModel?.name || '')}
                className="ml-2 px-4 py-2 border rounded-md text-sm bg-primary text-primary-foreground disabled:opacity-50"
              >
                {t('common.start')}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
