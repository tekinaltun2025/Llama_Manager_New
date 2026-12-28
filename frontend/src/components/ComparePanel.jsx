import { useEffect, useMemo, useRef, useState } from 'react';
import {
  Play,
  Loader2,
  Zap,
  Timer,
  Gauge,
  GitCompareArrows,
  AlertTriangle,
} from 'lucide-react';
import { modelsApi, chatApi, arenaApi } from '@/lib/api';
import { useT } from '@/lib/i18n';
import { errorText } from '@/lib/errors';

function finishLabel(reason, t) {
  if (!reason) return '—';
  if (reason === 'length') return t('arena.finishLength');
  if (reason === 'stop') return t('arena.finishStop');
  return reason;
}

function Metric({ label, value, hint }) {
  return (
    <div className="border p-2 rounded bg-muted">
      <div className="text-xs text-muted-foreground">{label}</div>
      <div className="font-mono font-bold">{value}</div>
      {hint && <div className="text-[10px] text-muted-foreground">{hint}</div>}
    </div>
  );
}

function Side({ title, model, setModel, models, output, stats, accent }) {
  const { t } = useT();
  return (
    <div className="border p-4 rounded-lg bg-card flex flex-col">
      <div className="flex items-center justify-between mb-3">
        <h3 className="font-semibold">{title}</h3>
        {stats && (
          <span className={`text-xs px-2 py-0.5 rounded ${accent}`}>
            {stats.tokens_per_s ? `${stats.tokens_per_s} tok/s` : '—'}
          </span>
        )}
      </div>

      <select
        value={model}
        onChange={(e) => setModel(e.target.value)}
        className="w-full bg-background border rounded px-2 py-1.5 text-sm mb-3"
      >
        <option value="">{t('arena.selectModel')}</option>
        {models.map((m) => (
          <option key={m.id} value={m.id}>{m.label}</option>
        ))}
      </select>

      <div className="flex-1 min-h-64 border rounded bg-muted/40 p-3 text-sm whitespace-pre-wrap overflow-auto max-h-80">
        {output || (
          <span className="text-xs text-muted-foreground">{t('arena.outputHere')}</span>
        )}
      </div>

      {stats && (
        <div className="mt-3 grid grid-cols-3 gap-2 text-xs">
          <div>
            <div className="text-muted-foreground">{t('arena.token')}</div>
            <div className="font-mono">{stats.tokens}</div>
          </div>
          <div>
            <div className="text-muted-foreground">{t('arena.time')}</div>
            <div className="font-mono">{stats.elapsed_s}s</div>
          </div>
          <div>
            <div className="text-muted-foreground">{t('arena.port')}</div>
            <div className="font-mono">{stats.port ?? t('pg.src.' + stats.source)}</div>
          </div>
        </div>
      )}
      {stats?.is_reasoning && (
        <div className="mt-2 text-[11px] text-warning-strong flex items-center gap-1">
          <AlertTriangle className="h-3 w-3" /> {t('arena.reasoning')}
        </div>
      )}
    </div>
  );
}

export default function ComparePanel() {
  const { t } = useT();

  // Seçenekler: id "kaynak:model". Çalışan Runner/çiftlik/NPU modelleri + yerel GGUF dosyaları
  // (dosyalar onay alınınca Runner'da yüklenir; çiftlik/NPU modelleri yalnızca hazırsa listelenir).
  const [models, setModels] = useState([]);
  const [modelA, setModelA] = useState('');
  const [modelB, setModelB] = useState('');
  const [prompt, setPrompt] = useState(t('arena.defaultPrompt'));
  const [nPredict, setNPredict] = useState(256);
  const [temperature, setTemperature] = useState(0.7);
  const [nCtx, setNCtx] = useState(2048);

  const [running, setRunning] = useState(false);
  const [elapsed, setElapsed] = useState(0);
  const [result, setResult] = useState(null);
  const [error, setError] = useState(null);
  const timerRef = useRef(null);

  const srcOf = (id) => id.split(':')[0];
  const modelOf = (id) => id.slice(srcOf(id).length + 1);

  // Çalışan hedefleri listenin başına koy (aynı id'li dosya satırını çıkar)
  const merge = (targets, list) => {
    const seen = new Set(targets.map((x) => x.id));
    const opts = targets.map((x) => ({ id: x.id, label: `${x.label} · ${t('pg.src.' + x.source)}` }));
    return [...opts, ...list.filter((m) => !seen.has(m.id))];
  };

  useEffect(() => {
    let alive = true;
    (async () => {
      try {
        const res = await modelsApi.list();
        const all = res.data || [];
        // mmproj adaptörleri ve geçersiz/küçük dosyalar sohbet modeli değildir
        const usable = all
          .filter((m) => (m.size_bytes ?? 0) > 1_000_000)
          .filter((m) => !/mmproj/i.test(m.name || ''))
          .sort((a, b) => (b.size_bytes ?? 0) - (a.size_bytes ?? 0));
        const targets = (await chatApi.targets().catch(() => ({ data: [] }))).data || [];
        const list = merge(targets, usable.map((m) => ({ id: `runner:${m.name}`, label: m.name, size: m.size_bytes })));
        if (!alive) return;
        setModels(list);
        // yalnızca çalışan modeller kendiliğinden seçilir: diskteki büyük model sorulmadan yüklenmez
        if (targets[0]) setModelA((prev) => prev || targets[0].id);
        if (targets[1]) setModelB((prev) => prev || targets[1].id);
      } catch (e) {
        if (alive) setError(t('arena.errList', { msg: e.message || e }));
      }
    })();
    return () => { alive = false; };
  }, []);

  useEffect(() => () => clearInterval(timerRef.current), []);

  const canRun = useMemo(
    () => Boolean(modelA && modelB && modelA !== modelB && prompt.trim() && !running),
    [modelA, modelB, prompt, running],
  );

  // Çalışmayan Runner modelleri belleğe yüklenecekse önce sorulur (null: vazgeçildi)
  const confirmLoad = async () => {
    const running = new Set(((await chatApi.targets()).data || []).map((x) => x.id));
    const missing = [modelA, modelB].filter((id) => id.startsWith('runner:') && !running.has(id));
    if (!missing.length) return false;
    const list = missing.map((id) => {
      const size = models.find((m) => m.id === id)?.size;
      return `- ${modelOf(id)}${size ? ` (${(size / 1e9).toFixed(1)} GB)` : ''}`;
    });
    return window.confirm(t('arena.confirmLoad', { list: list.join('\n') })) ? true : null;
  };

  const run = async () => {
    let autoLoad;
    try {
      autoLoad = await confirmLoad();
    } catch (e) {
      setError(e?.response?.data?.detail || e.message || t('arena.errCompare'));
      return;
    }
    if (autoLoad === null) return;
    setRunning(true);
    setError(null);
    setResult(null);
    setElapsed(0);
    const t0 = Date.now();
    timerRef.current = setInterval(() => setElapsed((Date.now() - t0) / 1000), 250);
    try {
      const res = await arenaApi.compare({
        model_a: modelOf(modelA),
        model_b: modelOf(modelB),
        source_a: srcOf(modelA),
        source_b: srcOf(modelB),
        prompt,
        n_predict: Number(nPredict),
        temperature: Number(temperature),
        auto_load: autoLoad,
        params: { n_ctx: Number(nCtx), n_gpu_layers: 99, n_threads: 16 },
      });
      setResult(res.data);
    } catch (e) {
      let msg = errorText(e?.response?.data?.detail || e.message || t('arena.errCompare'));
      // ileti model adı taşımıyorsa (ör. bellek reddi) hazır olmayan taraf adlandırılır; sıra sunucununkiyle aynı
      const running = await chatApi.targets().then((r) => new Set(r.data.map((x) => x.id)), () => null);
      const failed = running && [modelA, modelB]
        .sort((x, y) => (srcOf(x) === 'runner') - (srcOf(y) === 'runner'))
        .find((id) => !running.has(id));
      if (failed && !msg.includes(modelOf(failed))) msg = `${modelOf(failed)}: ${msg}`;
      setError(msg);
    } finally {
      clearInterval(timerRef.current);
      setRunning(false);
    }
  };

  const loadActive = async () => {
    try {
      const targets = (await chatApi.targets()).data || [];
      if (targets.length) {
        setModels((prev) => merge(targets, prev));
        setModelA(targets[0].id);
        if (targets[1]) setModelB(targets[1].id);
      }
    } catch { /* yoksay */ }
  };

  const sim = result?.similarity;
  const simLabel = sim == null ? '—' : `${(sim * 100).toFixed(1)}%`;

  return (
    <div className="space-y-6">
      <div className="flex justify-end">
        <button onClick={loadActive} className="text-xs px-3 py-1.5 border rounded hover:bg-accent">
          {t('arena.getRunning')}
        </button>
      </div>

      <p className="text-muted-foreground">
        {t('arena.intro')}
      </p>

      <div className="border p-4 rounded-lg bg-card space-y-3">
        <textarea
          value={prompt}
          onChange={(e) => setPrompt(e.target.value)}
          rows={3}
          className="w-full bg-background border rounded px-3 py-2 text-sm"
          placeholder={t('arena.promptPlaceholder')}
        />
        <div className="grid gap-3 sm:grid-cols-4 text-sm">
          <label className="space-y-1">
            <span className="text-xs text-muted-foreground">n_predict</span>
            <input type="number" min={8} max={4096} value={nPredict}
              onChange={(e) => setNPredict(e.target.value)}
              className="w-full bg-background border rounded px-2 py-1.5" />
          </label>
          <label className="space-y-1">
            <span className="text-xs text-muted-foreground">temperature</span>
            <input type="number" step="0.1" min={0} max={2} value={temperature}
              onChange={(e) => setTemperature(e.target.value)}
              className="w-full bg-background border rounded px-2 py-1.5" />
          </label>
          <label className="space-y-1">
            <span className="text-xs text-muted-foreground">n_ctx</span>
            <input type="number" step={512} min={512} max={32768} value={nCtx}
              onChange={(e) => setNCtx(e.target.value)}
              className="w-full bg-background border rounded px-2 py-1.5" />
          </label>
          <div className="flex items-end">
            <button
              onClick={run}
              disabled={!canRun}
              className="w-full inline-flex items-center justify-center gap-2 px-3 py-2 rounded bg-primary text-primary-foreground hover:bg-primary/90 disabled:opacity-50"
            >
              {running ? <Loader2 className="h-4 w-4 animate-spin" /> : <Play className="h-4 w-4" />}
              {running ? `${elapsed.toFixed(0)}s` : t('arena.compare')}
            </button>
          </div>
        </div>
        {modelA && modelB && modelA === modelB && (
          <div className="text-xs text-warning-strong">{t('arena.sameModel')}</div>
        )}
        {error && (
          <div className="text-xs text-danger-strong flex items-center gap-1">
            <AlertTriangle className="h-3 w-3" /> {String(error)}
          </div>
        )}
      </div>

      <div className="grid gap-6 md:grid-cols-2">
        <Side
          title={t('arena.sideA')}
          model={modelA} setModel={setModelA} models={models}
          output={result?.a?.output} stats={result?.a}
          accent="bg-info-strong/15 text-info"
        />
        <Side
          title={t('arena.sideB')}
          model={modelB} setModel={setModelB} models={models}
          output={result?.b?.output} stats={result?.b}
          accent="bg-alt-strong/15 text-alt"
        />
      </div>

      <div className="border p-4 rounded-lg bg-card">
        <h3 className="font-semibold mb-3">{t('arena.metrics')}</h3>
        <div className="grid gap-2 md:grid-cols-4 text-sm">
          <Metric
            label={t('arena.similarity')}
            value={simLabel}
            hint={sim == null ? undefined : t('arena.simHint')}
          />
          <Metric
            label={t('arena.speed')}
            value={`${result?.a?.tokens_per_s ?? '—'} / ${result?.b?.tokens_per_s ?? '—'}`}
            hint="token/s (llama-server timings)"
          />
          <Metric
            label={t('arena.promptSpeed')}
            value={`${result?.a?.prompt_tokens_per_s ?? '—'} / ${result?.b?.prompt_tokens_per_s ?? '—'}`}
            hint="token/s"
          />
          <Metric
            label={t('arena.winner')}
            value={result?.faster ? result.faster.replace(/\.gguf$/, '') : '—'}
            hint={result?.speedup ? t('arena.faster', { x: result.speedup }) : undefined}
          />
        </div>
        {result && (
          <div className="mt-3 flex flex-wrap gap-4 text-xs text-muted-foreground">
            <span className="inline-flex items-center gap-1"><Zap className="h-3 w-3" /> A: {result.a?.elapsed_s}s / B: {result.b?.elapsed_s}s</span>
            <span className="inline-flex items-center gap-1"><Timer className="h-3 w-3" /> A: {result.a?.tokens} tok / B: {result.b?.tokens} tok</span>
            <span className="inline-flex items-center gap-1"><Gauge className="h-3 w-3" /> port A:{result.a?.port} B:{result.b?.port}</span>
            <span className="inline-flex items-center gap-1"><GitCompareArrows className="h-3 w-3" /> {t('arena.finish', { a: finishLabel(result.a?.finish_reason, t), b: finishLabel(result.b?.finish_reason, t) })}</span>
          </div>
        )}
      </div>
    </div>
  );
}
