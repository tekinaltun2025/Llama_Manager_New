import { useEffect, useState } from 'react';
import { Settings, Database, Server, Cpu, Link2, RefreshCw, SlidersHorizontal, HardDrive, Trash2, Palette } from 'lucide-react';
import { useT } from '@/lib/i18n';
import { getLang } from '@/lib/i18n';
import { diskIcon } from '@/lib/utils';
import { settingsApi, modelsApi } from '@/lib/api';
import ApiAddresses from '@/components/ApiAddresses';
import ThemePicker from '@/components/ThemePicker';

// Bileşen dışında: içeride tanımlanınca her çizimde yeniden kurulur, alanlar odağı kaybeder
const Row = ({ label, value, hint }) => (
  <div className="space-y-1">
    <div className="text-xs uppercase tracking-wide text-muted-foreground">{label}</div>
    <div className="font-mono text-sm break-all rounded-md border border-border bg-secondary/40 px-3 py-2">
      {value || '—'}
    </div>
    {hint && <div className="text-[11px] text-muted-foreground/80">{hint}</div>}
  </div>
);

const Card = ({ icon: Icon, title, children }) => (
  <div className="rounded-xl border border-border bg-card p-5 space-y-4">
    <h3 className="flex items-center gap-2 font-semibold">
      <Icon className="h-4 w-4 text-primary" />
      {title}
    </h3>
    {children}
  </div>
);

const inputCls = 'w-full px-3 py-2 border rounded-md text-sm bg-input focus:outline-none focus:ring-2 focus:ring-primary';
const gb = (b) => (b == null ? '—' : `${(b / 1e9).toFixed(1)} GB`);

function Field({ label, hint, children }) {
  return (
    <label className="block space-y-1">
      <div className="text-xs uppercase tracking-wide text-muted-foreground">{label}</div>
      {children}
      {hint && <div className="text-[11px] text-muted-foreground/80">{hint}</div>}
    </label>
  );
}

/**
 * Ayarlar: değerler backend'in /api/config ucundan okunur. Sabit yol
 * göstermek yanıltıcıydı (GPU derlemesi /usr/bin'de değil); tek kaynak
 * çalışan yapılandırma.
 */
export default function SettingsPage() {
  const { t, lang } = useT();
  const [cfg, setCfg] = useState(null);
  const [error, setError] = useState('');
  const [form, setForm] = useState(null);
  const [meta, setMeta] = useState(null);
  const [msg, setMsg] = useState(null);
  const [disk, setDisk] = useState(null);
  const [del, setDel] = useState(null);
  const [typed, setTyped] = useState('');
  const [delMsg, setDelMsg] = useState(null);
  const [hidden, setHidden] = useState(null);
  const [hiddenError, setHiddenError] = useState(null);
  const [gone, setGone] = useState(null); // geri getirildi ama dosyası artık yok

  const loadSettings = async () => {
    try {
      const { data } = await settingsApi.get();
      setForm(data.values);
      setMeta(data);
    } catch (e) {
      setMsg({ ok: false, text: e.response?.data?.detail || t('settings.errRead') });
    }
  };

  const loadDisk = async () => {
    try {
      setDisk((await modelsApi.disk()).data);
    } catch (e) {
      setDelMsg({ ok: false, text: e.response?.data?.detail || t('settings.models.err') });
    }
  };

  const loadHidden = async () => {
    try {
      setHidden((await modelsApi.hidden()).data.hidden);
      setHiddenError(null);
    } catch (e) {
      setHiddenError(e.response?.data?.detail || t('settings.hidden.err'));
    }
  };

  const restore = async (name) => {
    try {
      const { data } = await modelsApi.restore(name);
      setGone(data.listed ? null : name);
    } catch (e) {
      setHiddenError(e.response?.data?.detail || t('farm.errOp'));
      return;
    }
    loadHidden();
    loadDisk();
  };

  const save = async () => {
    try {
      // yalnızca değiştirilen alanlar: eski kalmış sekme Çiftlik'teki açılış seçimini ezmesin
      const degisen = Object.fromEntries(Object.entries(form).filter(([k, v]) => v !== meta.values[k]));
      const { data } = await settingsApi.put(degisen);
      setForm(data.values);
      setMeta(data);
      setMsg({ ok: true, text: t('settings.saved') });
    } catch (e) {
      setMsg({ ok: false, text: e.response?.data?.detail || t('farm.errOp') });
    }
  };

  const remove = async () => {
    try {
      const { data } = await modelsApi.remove(del);
      setDelMsg({ ok: true, text: t('settings.models.deleted', { names: data.deleted.join(', ') }) });
    } catch (e) {
      setDelMsg({ ok: false, text: e.response?.data?.detail || t('farm.errOp') });
    }
    setDel(null);
    setTyped('');
    loadDisk();
    loadHidden();
  };

  const num = (key) => ({
    type: 'number',
    min: meta?.ranges?.[key]?.[0],
    max: meta?.ranges?.[key]?.[1],
    value: form?.[key] ?? '',
    onChange: (e) => setForm({ ...form, [key]: e.target.value === '' ? '' : Number(e.target.value) }),
    className: inputCls,
  });

  const load = async () => {
    try {
      const res = await fetch('/api/config', { headers: { 'X-Lang': getLang() } });
      if (!res.ok) throw new Error(`HTTP ${res.status}`);
      setCfg(await res.json());
      setError('');
    } catch (e) {
      setError(e.message || t('settings.errRead'));
    }
  };

  useEffect(() => {
    load();
    loadSettings();
    loadDisk();
    loadHidden();
  }, [lang]);

  return (
    <div className="space-y-6">
      <div className="flex items-center justify-between gap-3">
        <div className="flex items-center gap-2">
          <Settings className="h-5 w-5" />
          <h1 className="text-2xl font-bold">{t('settings.title')}</h1>
        </div>
        <button
          onClick={load}
          className="flex items-center gap-2 rounded-lg border border-border px-3 py-1.5 text-sm hover:bg-secondary"
        >
          <RefreshCw className="h-3.5 w-3.5" /> {t('common.refresh')}
        </button>
      </div>

      <p className="text-muted-foreground text-sm">
        {t('settings.intro1')} <code>backend/.env</code> {t('settings.intro2')}<code>MODELS_DIR</code>, <code>LLAMA_SERVER_PATH</code>{t('settings.intro3')}
      </p>

      {error && (
        <div className="rounded-lg border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm">
          {error}
        </div>
      )}

      <Card icon={Palette} title={t('settings.design.title')}>
        <ThemePicker />
      </Card>

      <Card icon={Link2} title={t('settings.api.title')}>
        <ApiAddresses />
      </Card>

      <div className="grid grid-cols-1 gap-6 md:grid-cols-2">
        <Card icon={SlidersHorizontal} title={t('settings.edit.title')}>
          {form && (
            <>
              <Field label={t('settings.f.language')} hint={t('settings.f.languageHint')}>
                <select value={form.language} onChange={(e) => setForm({ ...form, language: e.target.value })} className={inputCls}>
                  <option value="en">English</option>
                  <option value="tr">Türkçe</option>
                </select>
              </Field>
              <Field label={t('settings.f.margin')} hint={t('settings.f.marginHint')}>
                <input {...num('memory_margin_gb')} />
              </Field>
              <div className="grid grid-cols-2 gap-3">
                <Field label={t('settings.f.ctx')}>
                  <input {...num('runner_default_ctx')} />
                </Field>
                <Field label={t('settings.f.gpu')}>
                  <input {...num('runner_default_gpu_layers')} />
                </Field>
              </div>
              <Field label={t('settings.f.idle')} hint={t('settings.f.idleHint')}>
                <input {...num('idle_unload_minutes')} />
              </Field>
              <Field label={t('settings.f.startup')} hint={t('settings.f.startupHint')}>
                <select
                  value={form.startup_preset || ''}
                  onChange={(e) => setForm({ ...form, startup_preset: e.target.value || null })}
                  className={inputCls}
                >
                  <option value="">{t('settings.f.none')}</option>
                  {meta.presets.map((p) => (
                    <option key={p.id} value={p.id}>{p.name}</option>
                  ))}
                </select>
              </Field>
              <div className="flex items-center gap-3">
                <button onClick={save} className="rounded-lg border border-border px-3 py-1.5 text-sm hover:bg-secondary">
                  {t('settings.save')}
                </button>
                {msg && <span className={`text-sm ${msg.ok ? 'text-success' : 'text-destructive'}`}>{msg.text}</span>}
              </div>
            </>
          )}
          {!form && msg && <div className="text-sm text-destructive">{msg.text}</div>}
        </Card>

        <Card icon={HardDrive} title={t('settings.models.title')}>
          {disk && (
            <div className="text-sm text-muted-foreground">
              {t('settings.models.disk', { free: gb(disk.free_bytes), total: gb(disk.total_bytes) })}
            </div>
          )}
          {delMsg && <div className={`text-sm ${delMsg.ok ? 'text-success' : 'text-destructive'}`}>{delMsg.text}</div>}
          {disk?.models.length === 0 && <div className="text-sm text-muted-foreground">{t('settings.models.none')}</div>}
          <div className="max-h-80 overflow-auto divide-y divide-border">
            {disk?.models.map((m) => (
              <div key={m.name} className="flex items-center justify-between gap-2 py-2 text-sm">
                <div className="min-w-0">
                  <div className="truncate font-mono">
                    <span title={t(m.harici ? 'disk.external' : 'disk.local')}>{diskIcon(m.harici)}</span> {m.name}
                  </div>
                  <div className="text-xs text-muted-foreground">
                    {gb(m.size_bytes)}
                    {m.link && ` · ${t('settings.models.link')}`}
                  </div>
                </div>
                <button
                  onClick={() => { setDel(m.name); setTyped(''); setDelMsg(null); }}
                  className="shrink-0 rounded-md border border-destructive px-2 py-1 text-xs text-destructive hover:bg-destructive/10"
                >
                  <Trash2 className="inline h-3 w-3 mr-1" />
                  {t('settings.models.delete')}
                </button>
              </div>
            ))}
          </div>
          <div className="space-y-2 border-t border-border pt-3">
            <div className="text-xs uppercase tracking-wide text-muted-foreground">{t('settings.hidden.title')}</div>
            <div className="text-[11px] text-muted-foreground/80">{t('settings.hidden.hint')}</div>
            {hiddenError && <div className="text-sm text-destructive">{hiddenError}</div>}
            {gone && <div className="text-sm text-warning">{t('settings.hidden.gone', { name: gone })}</div>}
            {hidden?.length === 0 && <div className="text-sm text-muted-foreground">{t('settings.hidden.none')}</div>}
            <div className="max-h-48 overflow-auto divide-y divide-border">
              {hidden?.map((name) => (
                <div key={name} className="flex items-center justify-between gap-2 py-2 text-sm">
                  <div className="min-w-0 truncate font-mono" title={name}>{name}</div>
                  <button onClick={() => restore(name)} className="shrink-0 rounded-md border border-border px-2 py-1 text-xs hover:bg-secondary">
                    {t('settings.hidden.restore')}
                  </button>
                </div>
              ))}
            </div>
          </div>
        </Card>

        <Card icon={Server} title={t('settings.binaries')}>
          <Row label="llama-server" value={cfg?.llama_server_path} hint={t('settings.gpuHint')} />
          <Row label="llama-quantize" value={cfg?.llama_quantize_path} />
          <Row label="llama-bench" value={cfg?.llama_bench_path} />
        </Card>

        <Card icon={Database} title={t('settings.modelDir')}>
          <Row label={t('settings.mainDir')} value={cfg?.models_dir} />
          <Row
            label={t('settings.portRange')}
            value={cfg ? t('settings.portRangeVal', { start: cfg.server_port_start, host: cfg.llama_server_host }) : null}
            hint={t('settings.portHint')}
          />
        </Card>

        <Card icon={Cpu} title={t('settings.telemetry')}>
          <Row label={t('settings.sampling')} value={cfg ? `${cfg.telemetry_interval} s` : null} />
          <Row label={t('settings.wsChannels')} value="/ws/hardware · /ws/logs/{model}" />
        </Card>

        <Card icon={Settings} title={t('settings.version')}>
          <Row label={t('settings.app')} value={cfg?.app_name} />
          <Row label={t('settings.version')} value={cfg?.version} />
          <Row label="Backend" value={cfg ? t('settings.backendVal', { port: cfg.backend_port }) : null} />
        </Card>
      </div>

      {del && (
        <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4">
          <div className="w-full max-w-md space-y-3 rounded-xl border border-border bg-card p-5">
            <h3 className="font-semibold">{t('settings.models.confirmTitle')}</h3>
            <p className="text-sm text-muted-foreground">{t('settings.models.confirm')}</p>
            <div className="font-mono text-sm break-all">{del}</div>
            <input value={typed} onChange={(e) => setTyped(e.target.value)} className={inputCls} autoFocus />
            <div className="flex justify-end gap-2">
              <button onClick={() => setDel(null)} className="rounded-lg border border-border px-3 py-1.5 text-sm hover:bg-secondary">
                {t('common.cancel')}
              </button>
              <button
                disabled={typed !== del}
                onClick={remove}
                className="rounded-lg border border-destructive px-3 py-1.5 text-sm text-destructive hover:bg-destructive/10 disabled:opacity-50"
              >
                {t('settings.models.delete')}
              </button>
            </div>
          </div>
        </div>
      )}
    </div>
  );
}
