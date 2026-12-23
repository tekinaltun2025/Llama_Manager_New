import { useEffect, useState } from 'react';
import { Settings, Database, Server, Cpu, RefreshCw } from 'lucide-react';
import { useT } from '@/lib/i18n';
import { getLang } from '@/lib/i18n';

/**
 * Ayarlar: değerler backend'in /api/config ucundan okunur. Sabit yol
 * göstermek yanıltıcıydı (GPU derlemesi /usr/bin'de değil); tek kaynak
 * çalışan yapılandırma.
 */
export default function SettingsPage() {
  const { t, lang } = useT();
  const [cfg, setCfg] = useState(null);
  const [error, setError] = useState('');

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
  }, [lang]);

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

      <div className="grid gap-6 md:grid-cols-2">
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
    </div>
  );
}
