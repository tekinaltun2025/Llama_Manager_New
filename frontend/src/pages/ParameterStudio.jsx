import { useEffect, useState } from 'react';
import { Sliders, Save, Play, Trash2, RefreshCw } from 'lucide-react';
import { useT, getLang } from '@/lib/i18n';

/**
 * Parameter Studio — llama-server başlatma presetleri.
 *
 * Buradaki değerler süreç başlatılırken llama-server'a bayrak olarak geçer
 * (/api/runner/presets). Kaydet → preset, "Bu presetle başlat" → modeli
 * yeniden yükler. Sohbet başına anlık örnekleme için Playground kullanılır.
 */

const SLIDERS = [
  { key: 'n_ctx', label: 'ps.ctx', min: 512, max: 32768, step: 512, int: true },
  { key: 'n_gpu_layers', label: 'ps.gpuLayers', min: 0, max: 999, step: 1, int: true },
  { key: 'n_threads', label: 'ps.threads', min: 1, max: 64, step: 1, int: true },
  { key: 'n_batch', label: 'n_batch', min: 32, max: 2048, step: 32, int: true },
  { key: 'temperature', label: 'Temperature', min: 0, max: 2, step: 0.01 },
  { key: 'top_k', label: 'top_k', min: 0, max: 200, step: 1, int: true },
  { key: 'top_p', label: 'top_p', min: 0, max: 1, step: 0.01 },
  { key: 'min_p', label: 'min_p', min: 0, max: 0.5, step: 0.01 },
  { key: 'repeat_penalty', label: 'repeat_penalty', min: 1, max: 2, step: 0.01 },
  { key: 'presence_penalty', label: 'presence_penalty', min: 0, max: 2, step: 0.01 },
  { key: 'frequency_penalty', label: 'frequency_penalty', min: 0, max: 2, step: 0.01 },
  { key: 'seed', label: 'ps.seed', min: -1, max: 100000, step: 1, int: true },
];

const FLAGS = [
  { key: 'flash_attn', label: 'flash_attn' },
  { key: 'no_mmap', label: 'no_mmap' },
  { key: 'mlock', label: 'mlock' },
  { key: 'jinja', label: 'ps.jinja' },
];

const DEFAULTS = {
  n_ctx: 4096,
  n_gpu_layers: 99,
  n_threads: 8,
  n_batch: 512,
  temperature: 0.8,
  top_k: 40,
  top_p: 0.95,
  min_p: 0.0,
  repeat_penalty: 1.1,
  presence_penalty: 0.0,
  frequency_penalty: 0.0,
  seed: -1,
  flash_attn: false,
  no_mmap: true,
  mlock: false,
  jinja: true,
};

const fmt = (key, value) => {
  const spec = SLIDERS.find((s) => s.key === key);
  if (!spec || spec.int) return String(value);
  return Number(value).toFixed(2);
};

export default function ParameterStudio() {
  const { t, lang } = useT();
  const [presets, setPresets] = useState([]);
  const [name, setName] = useState('');
  const [params, setParams] = useState(DEFAULTS);
  const [models, setModels] = useState([]);
  const [model, setModel] = useState('');
  const [active, setActive] = useState([]);
  const [busy, setBusy] = useState('');
  const [msg, setMsg] = useState(null);

  const api = async (path, opts = {}) => {
    const res = await fetch(path, {
      headers: { 'Content-Type': 'application/json', 'X-Lang': getLang() },
      ...opts,
    });
    if (!res.ok) {
      const body = await res.text();
      throw new Error(`HTTP ${res.status}: ${body.slice(0, 160)}`);
    }
    return res.json();
  };

  const loadLists = async () => {
    try {
      const [p, m, a] = await Promise.all([
        api('/api/runner/presets'),
        api('/api/gguf/models'),
        api('/api/runner/active'),
      ]);
      setPresets(p);
      const names = (m || []).map((x) => x.name).filter((n) => !/mmproj/i.test(n));
      setModels(names);
      setModel((cur) => cur || names[0] || '');
      setActive(a || []);
    } catch (e) {
      setMsg({ type: 'err', text: e.message });
    }
  };

  useEffect(() => {
    loadLists();
  }, [lang]);

  const save = async () => {
    if (!name.trim()) {
      setMsg({ type: 'err', text: t('ps.errName') });
      return;
    }
    setBusy('save');
    try {
      await api('/api/runner/presets', {
        method: 'POST',
        body: JSON.stringify({ name: name.trim(), params }),
      });
      setMsg({ type: 'ok', text: t('ps.saved', { name: name.trim() }) });
      await loadLists();
    } catch (e) {
      setMsg({ type: 'err', text: e.message });
    } finally {
      setBusy('');
    }
  };

  const remove = async (presetName) => {
    setBusy(presetName);
    try {
      await api(`/api/runner/presets/${encodeURIComponent(presetName)}`, { method: 'DELETE' });
      await loadLists();
    } catch (e) {
      setMsg({ type: 'err', text: e.message });
    } finally {
      setBusy('');
    }
  };

  const launch = async () => {
    if (!name.trim() || !model) {
      setMsg({ type: 'err', text: t('ps.errNameModel') });
      return;
    }
    setBusy('launch');
    try {
      const d = await api(
        `/api/runner/load-from-preset/${encodeURIComponent(name.trim())}?model_name=${encodeURIComponent(model)}`,
        { method: 'POST' },
      );
      setMsg({ type: 'ok', text: `${model} → port ${d.port} (${d.status})` });
      await loadLists();
    } catch (e) {
      setMsg({ type: 'err', text: e.message });
    } finally {
      setBusy('');
    }
  };

  const edit = (preset) => {
    setName(preset.name);
    setParams({ ...DEFAULTS, ...preset.params });
    setMsg(null);
  };

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <Sliders className="h-5 w-5" />
          <h1 className="text-2xl font-bold">Parameter Studio</h1>
        </div>
        <button
          onClick={loadLists}
          className="flex items-center gap-2 rounded-lg border border-border px-3 py-1.5 text-sm hover:bg-secondary"
        >
          <RefreshCw className="h-3.5 w-3.5" /> {t('common.refresh')}
        </button>
      </div>

      <p className="text-sm text-muted-foreground">
        {t('ps.intro1')}<code>GET/POST /api/runner/presets</code>{t('ps.intro2')}
      </p>

      {msg && (
        <div
          className={`rounded-lg border px-3 py-2 text-sm ${
            msg.type === 'ok'
              ? 'border-emerald-500/40 bg-emerald-500/10 text-emerald-300'
              : 'border-destructive/40 bg-destructive/10 text-destructive'
          }`}
        >
          {msg.text}
        </div>
      )}

      <div className="grid gap-6 lg:grid-cols-3">
        <section className="rounded-xl border border-border bg-card p-5 space-y-3">
          <h3 className="font-semibold">{t('ps.presets')}</h3>
          {presets.length === 0 && (
            <p className="text-xs text-muted-foreground">{t('ps.noPresets')}</p>
          )}
          <div className="space-y-2">
            {presets.map((p) => (
              <div
                key={p.name}
                className={`rounded-lg border p-2.5 text-sm ${
                  p.name === name ? 'border-primary bg-primary/10' : 'border-border bg-secondary/40'
                }`}
              >
                <button onClick={() => edit(p)} className="w-full text-left">
                  <div className="font-medium truncate">{p.name}</div>
                  <div className="text-[11px] text-muted-foreground font-mono">
                    ctx {p.params?.n_ctx} · gl {p.params?.n_gpu_layers} · t {p.params?.n_threads} · T{' '}
                    {Number(p.params?.temperature ?? 0).toFixed(2)}
                  </div>
                </button>
                <button
                  onClick={() => remove(p.name)}
                  disabled={busy === p.name}
                  className="mt-1 inline-flex items-center gap-1 text-[11px] text-destructive hover:underline disabled:opacity-40"
                >
                  <Trash2 className="h-3 w-3" /> {t('ps.delete')}
                </button>
              </div>
            ))}
          </div>

          <div className="pt-2 border-t border-border space-y-2">
            <div className="text-xs uppercase tracking-wide text-muted-foreground">{t('ps.running')}</div>
            {active.length === 0 && <p className="text-xs text-muted-foreground">{t('ps.none')}</p>}
            {active.map((a) => (
              <div key={a.port} className="text-[11px] font-mono text-muted-foreground truncate">
                :{a.port} {a.model_name} · {a.status}
              </div>
            ))}
          </div>
        </section>

        <section className="lg:col-span-2 rounded-xl border border-border bg-card p-5 space-y-4">
          <div className="flex flex-wrap items-end gap-3">
            <div className="flex-1 min-w-[12rem]">
              <label className="block text-xs text-muted-foreground mb-1">{t('ps.presetName')}</label>
              <input
                value={name}
                onChange={(e) => setName(e.target.value)}
                placeholder={t('ps.presetPlaceholder')}
                className="w-full rounded-lg border border-border bg-background px-3 py-1.5 text-sm"
              />
            </div>
            <div className="min-w-[14rem]">
              <label className="block text-xs text-muted-foreground mb-1">Model</label>
              <select
                value={model}
                onChange={(e) => setModel(e.target.value)}
                className="w-full rounded-lg border border-border bg-background px-3 py-1.5 text-sm font-mono"
              >
                <option value="">{t('ps.pick')}</option>
                {models.map((m) => (
                  <option key={m} value={m}>
                    {m}
                  </option>
                ))}
              </select>
            </div>
          </div>

          <div className="grid gap-4 sm:grid-cols-2 xl:grid-cols-3">
            {SLIDERS.map((s) => (
              <div key={s.key}>
                <div className="flex justify-between text-xs text-muted-foreground">
                  <span>{t(s.label)}</span>
                  <span className="font-mono text-foreground/90">{fmt(s.key, params[s.key])}</span>
                </div>
                <input
                  type="range"
                  min={s.min}
                  max={s.max}
                  step={s.step}
                  value={params[s.key]}
                  onChange={(e) =>
                    setParams((p) => ({ ...p, [s.key]: e.target.valueAsNumber }))
                  }
                  className="w-full accent-primary"
                />
              </div>
            ))}
          </div>

          <div className="flex flex-wrap gap-4 pt-1">
            {FLAGS.map((f) => (
              <label key={f.key} className="flex items-center gap-2 text-xs text-muted-foreground cursor-pointer">
                <input
                  type="checkbox"
                  checked={!!params[f.key]}
                  onChange={(e) => setParams((p) => ({ ...p, [f.key]: e.target.checked }))}
                  className="accent-primary"
                />
                {t(f.label)}
              </label>
            ))}
          </div>

          <div className="flex flex-wrap gap-2 pt-2">
            <button
              onClick={save}
              disabled={busy === 'save'}
              className="inline-flex items-center gap-2 rounded-lg bg-primary px-4 py-2 text-sm text-primary-foreground hover:bg-primary/90 disabled:opacity-50"
            >
              <Save className="h-4 w-4" /> {busy === 'save' ? t('ps.saving') : t('ps.saveAs')}
            </button>
            <button
              onClick={launch}
              disabled={busy === 'launch'}
              className="inline-flex items-center gap-2 rounded-lg border border-border px-4 py-2 text-sm hover:bg-secondary disabled:opacity-50"
            >
              <Play className="h-4 w-4" /> {busy === 'launch' ? t('ps.launching') : t('ps.launch')}
            </button>
            <button
              onClick={() => {
                setParams(DEFAULTS);
                setMsg(null);
              }}
              className="inline-flex items-center gap-2 rounded-lg border border-border px-4 py-2 text-sm hover:bg-secondary"
            >
              {t('ps.reset')}
            </button>
          </div>
        </section>
      </div>
    </div>
  );
}
