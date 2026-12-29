import { useState, useEffect, useRef, useCallback } from 'react';
import {
  Boxes,
  Gauge,
  Loader2,
  Play,
  RefreshCw,
  CheckCircle2,
  XCircle,
  Ban,
  Cpu,
  FileDown,
  HardDrive,
  Clock,
} from 'lucide-react';
import { ggufApi, studioApi } from '@/lib/api';
import { useT } from '@/lib/i18n';
import { diskIcon } from '@/lib/utils';

function Card({ children, className = '' }) {
  return <div className={`rounded-xl border border-border bg-card p-5 ${className}`}>{children}</div>;
}

function Stat({ label, value, unit = '' }) {
  return (
    <div className="rounded-lg border border-border bg-secondary/40 p-3 min-w-0">
      <div className="text-[10px] uppercase tracking-wide text-muted-foreground">{label}</div>
      <div className="font-mono text-sm truncate">
        {value}
        {unit && <span className="ml-1 text-[10px] text-muted-foreground">{unit}</span>}
      </div>
    </div>
  );
}

const statusStyle = {
  running: 'text-warning',
  done: 'text-success',
  failed: 'text-danger',
  cancelled: 'text-muted-foreground',
};

function JobLog({ job }) {
  const { t } = useT();
  const ref = useRef(null);
  useEffect(() => {
    if (ref.current) ref.current.scrollTop = ref.current.scrollHeight;
  }, [job?.output?.length]);

  if (!job) return null;
  const lines = job.output || [];

  return (
    <div className="space-y-2">
      <div className="flex items-center gap-2 text-xs">
        <span className={`font-medium ${statusStyle[job.status] || ''}`}>{statusStyle[job.status] ? t('st.job.' + job.status) : job.status}</span>
        <span className="text-muted-foreground font-mono">{job.id}</span>
        {job.exit_code !== null && job.exit_code !== undefined && (
          <span className="text-muted-foreground">· exit {job.exit_code}</span>
        )}
        <span className="text-muted-foreground">{t('st.lines', { n: lines.length })}</span>
      </div>
      <pre
        ref={ref}
        className="max-h-72 overflow-auto rounded-lg bg-log-inset p-3 text-[11px] leading-relaxed font-mono whitespace-pre-wrap text-foreground/90"
      >
{lines.length ? lines.join('\n') : t('st.waitOutput')}
      </pre>
    </div>
  );
}

export default function Studio() {
  const { t } = useT();
  const [models, setModels] = useState([]);
  const [selected, setSelected] = useState('');
  const [methods, setMethods] = useState([]);
  const [devices, setDevices] = useState([]);
  const [error, setError] = useState(null);

  // quantize
  const [method, setMethod] = useState('Q4_K_M');
  const [outputName, setOutputName] = useState('');
  const [qThreads, setQThreads] = useState(8);
  const [allowRequant, setAllowRequant] = useState(true);
  const [leaveOutput, setLeaveOutput] = useState(false);
  const [pure, setPure] = useState(false);
  const [dryRun, setDryRun] = useState(false);

  // bench
  const [threads, setThreads] = useState(8);
  const [nPrompt, setNPrompt] = useState(128);
  const [nGen, setNGen] = useState(128);
  const [ngl, setNgl] = useState(99);
  const [reps, setReps] = useState(1);

  // job takibi
  const [jobId, setJobId] = useState(null);
  const [job, setJob] = useState(null);
  const [pollError, setPollError] = useState(null);
  const pollRef = useRef(null);

  const loadModels = useCallback(async () => {
    try {
      const res = await ggufApi.listWithMeta();
      const list = Array.isArray(res.data) ? res.data : res.data.models || [];
      setModels(list);
      setSelected((prev) => prev || list[0]?.path || '');
    } catch (e) {
      setError(t('st.errList', { msg: e?.message || t('st.errGeneric') }));
    }
  }, []);

  useEffect(() => {
    loadModels();
    studioApi.methods().then((r) => setMethods(r.data)).catch(() => {});
    studioApi.devices().then((r) => setDevices(r.data.lines || [])).catch(() => {});
    // sayfaya dönünce süren (yoksa en son) işe yeniden bağlan; liste yeniden eskiye
    studioApi
      .jobs()
      .then(({ data }) => {
        const pick = data.find((j) => j.status === 'running') || data[0];
        if (pick) setJobId((prev) => prev || pick.id);
      })
      .catch((e) => setError(e?.response?.data?.detail || e.message));
  }, [loadModels]);

  const current = models.find((m) => m.path === selected);

  useEffect(() => {
    if (current) {
      const base = (current.name || '').replace(/\.gguf$/i, '');
      setOutputName(`${base}-${method}.gguf`);
    }
  }, [selected, method]);

  // İş bitene kadar 1.5 sn'de bir sorgula
  useEffect(() => {
    if (!jobId) return;
    let stopped = false;

    const tick = async () => {
      try {
        const res = await studioApi.job(jobId, 400);
        if (stopped) return;
        setJob(res.data);
        setPollError(null);
        if (res.data.status !== 'running') {
          clearInterval(pollRef.current);
          if (res.data.kind === 'quantize' && res.data.status === 'done') loadModels();
        }
      } catch (e) {
        if (stopped) return;
        if (e.response?.status === 404) {
          // sunucu işi unutmuş (yeniden başlamış): "çalışıyor"da takılı kalma
          clearInterval(pollRef.current);
          setJobId(null);
          setJob(null);
          setPollError(t('st.jobGone'));
        } else {
          setPollError(t('st.pollErr', { msg: e.response?.data?.detail || e.message }));
        }
      }
    };

    tick();
    pollRef.current = setInterval(tick, 1500);
    return () => {
      stopped = true;
      clearInterval(pollRef.current);
    };
  }, [jobId, loadModels]);

  const startQuantize = async () => {
    if (!current) return;
    setError(null);
    setPollError(null);
    setJob(null);
    try {
      const res = await studioApi.quantize(current.path, outputName, method, {
        n_threads: qThreads,
        allow_requantize: allowRequant,
        leave_output_tensor: leaveOutput,
        pure,
        dry_run: dryRun,
      });
      setJobId(res.data.id);
    } catch (e) {
      setError(e?.response?.data?.detail || e.message);
    }
  };

  const startBench = async () => {
    if (!current) return;
    setError(null);
    setPollError(null);
    setJob(null);
    try {
      const res = await studioApi.bench(current.path, threads, nPrompt, nGen, ngl, reps);
      setJobId(res.data.id);
    } catch (e) {
      setError(e?.response?.data?.detail || e.message);
    }
  };

  const cancel = async () => {
    if (!jobId) return;
    setError(null);
    try {
      await studioApi.cancelJob(jobId);
    } catch (e) {
      setError(e?.response?.data?.detail || e.message);
    }
  };

  const busy = job?.status === 'running';
  const benchRows = job?.result?.rows || [];
  const benchSummary = job?.result?.summary || {};
  const benchMeta = job?.result?.meta || {};

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between gap-4 flex-wrap">
        <div>
          <h1 className="text-2xl font-semibold flex items-center gap-2">
            <Boxes className="w-6 h-6 text-primary" /> Quantize & Bench
          </h1>
          <p className="text-sm text-muted-foreground mt-1">
            {t('st.intro')}
          </p>
        </div>
        <button
          onClick={loadModels}
          className="flex items-center gap-2 rounded-lg border border-border px-3 py-2 text-sm hover:bg-secondary"
        >
          <RefreshCw className="w-4 h-4" /> {t('common.refresh')}
        </button>
      </div>

      {[error, pollError].filter(Boolean).map((msg) => (
        <div key={msg} className="flex items-start gap-2 rounded-lg border border-destructive/40 bg-destructive/10 p-3 text-sm">
          <XCircle className="w-4 h-4 mt-0.5 text-destructive shrink-0" />
          <span>{msg}</span>
        </div>
      ))}

      <Card>
        <label className="text-sm font-medium">{t('st.sourceModel')}</label>
        <select
          value={selected}
          onChange={(e) => setSelected(e.target.value)}
          className="mt-2 w-full rounded-lg border border-border bg-background px-3 py-2 text-sm font-mono"
        >
          <option value="">{t('arena.selectModel')}</option>
          {models.map((m) => (
            <option key={m.path} value={m.path}>
              {diskIcon(m.harici)} {m.name} — {m.size_bytes ? (m.size_bytes / 1e9).toFixed(2) + ' GB' : '?'}
            </option>
          ))}
        </select>

        {current && (
          <div className="mt-3 grid grid-cols-2 md:grid-cols-4 gap-2">
            <Stat label="Model" value={current.name} />
            <Stat
              label={t('st.size')}
              value={current.size_bytes ? (current.size_bytes / 1e9).toFixed(2) : '—'}
              unit="GB"
            />
            <Stat label={t('st.path')} value={<span className="break-all">{current.path}</span>} />
            <Stat label={t('st.device')} value={devices.length ? devices.join(' · ') : 'CPU'} />
          </div>
        )}
      </Card>

      <div className="grid grid-cols-1 lg:grid-cols-2 gap-6">
        {/* QUANTIZE */}
        <Card className="space-y-4">
          <div className="flex items-center gap-2">
            <FileDown className="w-5 h-5 text-primary" />
            <h2 className="font-medium">Quantize</h2>
          </div>

          <div className="space-y-1">
            <label className="text-sm text-muted-foreground">{t('st.quantType')}</label>
            <select
              value={method}
              onChange={(e) => setMethod(e.target.value)}
              className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm"
            >
              {(methods.length ? methods : [{ id: 'Q4_K_M', bpw: 4.9, note: t('st.recommended') }]).map((m) => (
                <option key={m.id} value={m.id}>
                  {m.id} — {m.bpw} bpw, {m.note}
                </option>
              ))}
            </select>
          </div>

          <div className="space-y-1">
            <label className="text-sm text-muted-foreground">{t('st.outName')}</label>
            <input
              value={outputName}
              onChange={(e) => setOutputName(e.target.value)}
              className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm font-mono"
            />
          </div>

          <div className="space-y-1">
            <label className="text-sm text-muted-foreground">{t('st.thread')}</label>
            <input
              type="number"
              min={1}
              max={128}
              value={qThreads}
              onChange={(e) => setQThreads(parseInt(e.target.value) || 1)}
              className="w-full rounded-lg border border-border bg-background px-3 py-2 text-sm font-mono"
            />
          </div>

          <div className="grid grid-cols-2 gap-2 text-xs">
            {[
              ['allowRequant', 'allow_requantize', allowRequant, setAllowRequant,
                t('st.hint.requant')],
              ['leaveOutput', 'leave_output_tensor', leaveOutput, setLeaveOutput,
                t('st.hint.leaveOut')],
              ['pure', 'pure', pure, setPure, t('st.hint.pure')],
              ['dryRun', 'dry_run', dryRun, setDryRun, t('st.hint.dry')],
            ].map(([key, label, value, setter, hint]) => (
              <label
                key={key}
                title={hint}
                className="flex items-center gap-2 rounded-lg border border-border px-2.5 py-1.5 cursor-pointer hover:bg-secondary/50"
              >
                <input
                  type="checkbox"
                  checked={value}
                  onChange={(e) => setter(e.target.checked)}
                  className="accent-primary"
                />
                <span className="font-mono">{label}</span>
              </label>
            ))}
          </div>

          <p className="text-xs text-muted-foreground flex items-start gap-1.5">
            <Clock className="w-3.5 h-3.5 mt-0.5 shrink-0" />
            {t('st.cpuNote')}
          </p>

          <button
            onClick={startQuantize}
            disabled={!current || busy}
            className="flex w-full items-center justify-center gap-2 rounded-lg bg-primary px-4 py-2 text-sm font-medium text-primary-foreground disabled:opacity-40"
          >
            {busy && job?.kind === 'quantize' ? (
              <><Loader2 className="w-4 h-4 animate-spin" /> {t('st.quantizing')}</>
            ) : (
              <><Play className="w-4 h-4" /> {t('st.startQuant')}</>
            )}
          </button>
        </Card>

        {/* BENCH */}
        <Card className="space-y-4">
          <div className="flex items-center gap-2">
            <Gauge className="w-5 h-5 text-primary" />
            <h2 className="font-medium">Benchmark</h2>
          </div>

          <div className="grid grid-cols-2 gap-3">
            <div className="space-y-1">
              <label className="text-xs text-muted-foreground flex items-center gap-1">
                <Cpu className="w-3 h-3" /> {t('st.thread')}
              </label>
              <input type="number" min={1} max={128} value={threads}
                onChange={(e) => setThreads(parseInt(e.target.value) || 1)}
                className="w-full rounded-lg border border-border bg-background px-3 py-1.5 text-sm font-mono" />
            </div>
            <div className="space-y-1">
              <label className="text-xs text-muted-foreground flex items-center gap-1">
                <HardDrive className="w-3 h-3" /> {t('st.ngl')}
              </label>
              <input type="number" min={0} max={999} value={ngl}
                onChange={(e) => setNgl(parseInt(e.target.value) || 0)}
                className="w-full rounded-lg border border-border bg-background px-3 py-1.5 text-sm font-mono" />
            </div>
            <div className="space-y-1">
              <label className="text-xs text-muted-foreground">n_prompt</label>
              <input type="number" min={16} max={4096} step={16} value={nPrompt}
                onChange={(e) => setNPrompt(parseInt(e.target.value) || 128)}
                className="w-full rounded-lg border border-border bg-background px-3 py-1.5 text-sm font-mono" />
            </div>
            <div className="space-y-1">
              <label className="text-xs text-muted-foreground">n_gen</label>
              <input type="number" min={16} max={2048} step={16} value={nGen}
                onChange={(e) => setNGen(parseInt(e.target.value) || 128)}
                className="w-full rounded-lg border border-border bg-background px-3 py-1.5 text-sm font-mono" />
            </div>
            <div className="space-y-1 col-span-2">
              <label className="text-xs text-muted-foreground">{t('st.repetition')}</label>
              <input type="number" min={1} max={10} value={reps}
                onChange={(e) => setReps(parseInt(e.target.value) || 1)}
                className="w-full rounded-lg border border-border bg-background px-3 py-1.5 text-sm font-mono" />
            </div>
          </div>

          <p className="text-xs text-muted-foreground">
            {t('st.ppTg')}
          </p>

          <button
            onClick={startBench}
            disabled={!current || busy}
            className="flex w-full items-center justify-center gap-2 rounded-lg bg-primary px-4 py-2 text-sm font-medium text-primary-foreground disabled:opacity-40"
          >
            {busy && job?.kind === 'bench' ? (
              <><Loader2 className="w-4 h-4 animate-spin" /> {t('st.measuring')}</>
            ) : (
              <><Play className="w-4 h-4" /> {t('st.runBench')}</>
            )}
          </button>
        </Card>
      </div>

      {benchRows.length > 0 && (
        <Card>
          <h2 className="font-medium mb-3 flex items-center gap-2">
            <CheckCircle2 className="w-4 h-4 text-success" /> {t('st.results')}
            {benchMeta.model_type && (
              <span className="ml-2 text-xs font-normal text-muted-foreground font-mono">
                {benchMeta.model_type} · {benchMeta.backends} · {benchMeta.build_number}
              </span>
            )}
          </h2>

          <div className="grid grid-cols-2 md:grid-cols-4 gap-2 mb-4">
            <Stat label={t('st.pp')} value={benchSummary.pp_ts ?? '—'} unit="t/s" />
            <Stat label={t('st.tg')} value={benchSummary.tg_ts ?? '—'} unit="t/s" />
            <Stat label="CPU" value={<span className="text-[11px]">{benchMeta.cpu_info || '—'}</span>} />
            <Stat label="GPU" value={<span className="text-[11px]">{benchMeta.gpu_info || t('st.none')}</span>} />
          </div>

          <div className="overflow-x-auto">
            <table className="w-full text-sm">
              <thead className="text-xs text-muted-foreground border-b border-border">
                <tr>
                  <th className="text-left py-2 font-medium">{t('st.test')}</th>
                  <th className="text-left py-2 font-medium">Model</th>
                  <th className="text-right py-2 font-medium">n_prompt</th>
                  <th className="text-right py-2 font-medium">n_gen</th>
                  <th className="text-right py-2 font-medium">{t('st.speed')}</th>
                  <th className="text-right py-2 font-medium">± std</th>
                  <th className="text-left py-2 font-medium pl-4">Backend</th>
                </tr>
              </thead>
              <tbody className="font-mono text-xs">
                {benchRows.map((r, i) => (
                  <tr key={i} className="border-b border-border/50 last:border-0">
                    <td className="py-1.5">{r.test}</td>
                    <td className="py-1.5 truncate max-w-[16rem]">{r.model}</td>
                    <td className="py-1.5 text-right">{r.n_prompt ?? '—'}</td>
                    <td className="py-1.5 text-right">{r.n_gen ?? '—'}</td>
                    <td className="py-1.5 text-right font-semibold text-primary">{r.avg_ts ?? '—'}</td>
                    <td className="py-1.5 text-right text-muted-foreground">{r.stddev_ts ?? '—'}</td>
                    <td className="py-1.5 pl-4 text-muted-foreground">{r.backend}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </Card>
      )}

      {job && (
        <Card className="space-y-3">
          <div className="flex items-center gap-2">
            <span className="text-sm font-medium">
              {t('st.output', { kind: job.kind === 'quantize' ? 'Quantize' : 'Benchmark' })}
            </span>
            {busy && (
              <button
                onClick={cancel}
                className="ml-auto flex items-center gap-1.5 rounded-lg border border-border px-2.5 py-1 text-xs hover:bg-secondary"
              >
                <Ban className="w-3.5 h-3.5" /> {t('common.cancel')}
              </button>
            )}
            {job.status === 'failed' && job.error && (
              <span className="text-xs text-destructive">{job.error}</span>
            )}
          </div>
          <JobLog job={job} />
        </Card>
      )}
    </div>
  );
}
