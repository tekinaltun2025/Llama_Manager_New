import { useState } from 'react';
import { Link } from 'react-router-dom';
import { farmApi, usageApi } from '@/lib/api';
import { useModelStore } from '@/store';
import { useT } from '@/lib/i18n';
import { usePoll } from '@/hooks/usePoll';
import { colorFor } from '@/lib/colors';
import { gibToGb } from '@/lib/utils';
import ApiAddresses from '@/components/ApiAddresses';
import MemoryBar from '@/components/MemoryBar';
import { SpeedChart, DailyChart, num } from '@/components/UsageCharts';

const DURUM = { uretiyor: 'bg-success-strong/15 text-success', okuyor: 'bg-warning-strong/15 text-warning' };
const CARD = 'rounded-xl border border-border bg-card p-4 sm:p-5';

function Tile({ label, value, fill, hint }) {
  return (
    <div className="rounded-xl border border-border bg-card p-4" title={hint || undefined}>
      <div className="text-xs text-muted-foreground">{label}</div>
      <div className="mt-1 text-2xl font-semibold">{value}</div>
      <div className="mt-2 h-1.5 overflow-hidden rounded-full bg-primary/20">
        <div className="h-full rounded-full bg-primary" style={{ width: `${Math.min(100, fill || 0)}%` }} />
      </div>
    </div>
  );
}

function Resources() {
  const { t, lang } = useT();
  const hw = useModelStore((s) => s.hardware);
  const known = hw.ram_total > 0; // ilk telemetri gelmeden sıfır gösterilmez
  const show = (v, unit) => (known && v != null ? `${num(v, lang)}${unit}` : '–');
  const gb = (mib) => num(gibToGb(mib / 1024), lang);
  return (
    <section className="space-y-3">
      <h2 className="text-lg font-semibold">{t('home.resources')}</h2>
      <div className="tiles grid grid-cols-2 gap-3 sm:grid-cols-[repeat(auto-fit,minmax(7.5rem,1fr))]">
        <Tile label="CPU" value={show(hw.cpu_percent, '%')} fill={hw.cpu_percent} />
        <Tile label="GPU" value={show(hw.gpu_util, '%')} fill={hw.gpu_util} hint={hw.gpu_name} />
        <Tile label={t('home.gpuTemp')} value={show(hw.gpu_temp, '°C')} fill={hw.gpu_temp} />
        <Tile label="RAM" value={known ? `${gb(hw.ram_used)} / ${gb(hw.ram_total)} GB` : '–'} fill={hw.ram_percent} />
        {hw.gpu_backend !== 'ROCm/UMA' && hw.vram_total > 0 && (
          <Tile label="VRAM" value={`${gb(hw.vram_used)} / ${gb(hw.vram_total)} GB`} fill={hw.vram_percent} />
        )}
      </div>
    </section>
  );
}

// Açık ve yüklenen modeller: çiftlik kartları, NPU, vLLM ve Runner süreçleri
function loadedModels(farm, live) {
  const open = (o) => o.durum === 'acik' || o.durum === 'yukleniyor';
  const file = (m) => m?.replace(/(-\d{5}-of-\d{5})?\.(gguf|bin)$/, '');
  const rows = [];
  for (const o of farm.ogeler.filter((o) => open(o) && (o.tur === 'model' || o.tur === 'stt'))) {
    const runner = o.runner_id && `runner:${o.runner_id}`;
    const id = runner && !live[o.id] ? runner : o.id;
    const row = { id, ad: o.ad, dosya: file(o.model), gb: o.bellek_gb, loading: o.durum === 'yukleniyor' };
    rows.push(row);
    // aynı model hem çiftlikte hem Runner'da açıksa ikinci süreç ayrı satır
    if (id === o.id && runner && live[runner]) rows.push({ ...row, id: runner, ad: live[runner].ad, gb: null, loading: false });
  }
  for (const n of [farm.npu, farm.vllm]) {
    if (n && open(n)) rows.push({ id: n.id, ad: n.ad, dosya: n.model, gb: n.bellek_gb, loading: n.durum === 'yukleniyor' });
  }
  for (const r of farm.runner.filter(open))
    rows.push({ id: `runner:${r.id}`, ad: r.ad, dosya: file(r.id), gb: r.bellek_gb, loading: r.durum === 'yukleniyor' });
  return rows;
}

function Stat({ label, children }) {
  return (
    <div className="min-w-0">
      <div className="text-[11px] text-muted-foreground">{label}</div>
      <div className="text-sm font-medium tabular-nums">{children}</div>
    </div>
  );
}

// Son 1 dakikadaki ortalama token/sn: seri örneklerinden (her model için, yalnız hız bilinenler)
function ortalama1dk(usage, id) {
  const son = (usage?.seri || []).filter((p) => p.t >= usage.simdi - 60 && p.h?.[id] != null);
  if (!son.length) return null;
  return son.reduce((a, p) => a + p.h[id], 0) / son.length;
}

function LoadedModels({ farm, usage }) {
  const { t, lang } = useT();
  const live = Object.fromEntries((usage?.canli || []).map((m) => [m.id, m]));
  const today = usage?.gunler[usage.gunler.length - 1]?.modeller || {};
  const rows = farm && loadedModels(farm, live);
  return (
    <section className="space-y-3">
      <h2 className="text-lg font-semibold">{t('home.loaded')}</h2>
      {!rows ? (
        <div className={`${CARD} text-sm text-muted-foreground`}>{t('common.loading')}</div>
      ) : !rows.length ? (
        <div className={`${CARD} text-sm text-muted-foreground`}>
          {t('home.noModels')}{' '}
          <Link to="/farm" className="text-primary underline">{t('home.openFarm')}</Link>
        </div>
      ) : (
        <div className="divide-y divide-border rounded-xl border border-border bg-card">
          {rows.map((r) => {
            const m = live[r.id];
            const day = today[r.id];
            const approx = day?.yaklasik || m?.yaklasik ? '≈ ' : '';
            return (
              <div key={r.id} className="grid items-center gap-3 p-4 md:grid-cols-[minmax(0,1fr)_minmax(0,1.6fr)]">
                <div className="min-w-0">
                  <div className="flex items-center gap-2 font-semibold">
                    <span className="h-2.5 w-2.5 shrink-0 rounded-full" style={{ backgroundColor: colorFor(r.id) }} />
                    <span className="min-w-0 [overflow-wrap:anywhere]">{r.ad}</span>
                  </div>
                  {r.dosya && <div className="truncate text-xs text-muted-foreground" title={r.dosya}>{r.dosya}</div>}
                </div>
                <div className="grid grid-cols-2 gap-x-2 gap-y-3 sm:grid-cols-4">
                  <Stat label={t('farm.memory')}>{r.gb != null ? `${num(gibToGb(r.gb), lang)} GB` : '–'}</Stat>
                  <Stat label={t('home.tps')}>{m?.hiz != null ? num(m.hiz, lang) : '–'}</Stat>
                  <Stat label={t('home.tps1m')}>{ortalama1dk(usage, r.id) != null ? num(ortalama1dk(usage, r.id), lang) : '–'}</Stat>
                  <Stat label={t('home.tpsPeak')}>{m?.en_yuksek ? num(m.en_yuksek, lang) : '–'}</Stat>
                  <Stat label={t('home.state')}>
                    {r.loading || m?.durum ? (
                      <span className={`inline-block rounded-pill px-2 py-0.5 text-xs ${r.loading ? DURUM.okuyor : DURUM[m.durum] || 'bg-secondary text-muted-foreground'}`}>
                        {t(r.loading ? 'farm.state.yukleniyor' : `home.state.${m.durum}`)}
                      </span>
                    ) : '–'}
                  </Stat>
                  <Stat label={t('home.tokensToday')}>{m || day ? `${approx}${num(day?.uretilen || 0, lang)}` : '–'}</Stat>
                  <Stat label={t('home.requestsToday')}>{m || day ? `≈ ${num(day?.istek || 0, lang)}` : '–'}</Stat>
                </div>
              </div>
            );
          })}
        </div>
      )}
    </section>
  );
}

function Charts({ usage }) {
  const { t, lang } = useT();
  const today = Object.values(usage.gunler[usage.gunler.length - 1].modeller);
  const sum = (k) => num(today.reduce((s, m) => s + m[k], 0), lang);
  const approx = today.some((m) => m.yaklasik) ? '≈ ' : '';
  const anyApprox = usage.canli.some((m) => m.yaklasik) || usage.gunler.some((d) => Object.values(d.modeller).some((m) => m.yaklasik));
  return (
    <section className="space-y-3">
      <h2 className="text-lg font-semibold">{t('home.usage')}</h2>
      <div className="tiles grid grid-cols-3 gap-3">
        {[
          ['home.tokensToday', `${approx}${sum('uretilen')}`],
          ['home.promptToday', `${approx}${sum('prompt')}`],
          ['home.requestsToday', `≈ ${sum('istek')}`],
        ].map(([k, v]) => (
          <div key={k} className="min-w-0 rounded-xl border border-border bg-card p-3 sm:p-4">
            <div className="text-xs text-muted-foreground">{t(k)}</div>
            <div className="mt-1 text-lg font-semibold [overflow-wrap:anywhere] sm:text-2xl">{v}</div>
          </div>
        ))}
      </div>
      <p className="text-xs text-muted-foreground">
        {t('home.requestsNote')}
        {anyApprox && ` ${t('home.approxNote')}`}
      </p>
      <div className="charts space-y-3">
        <div className={`${CARD} space-y-2`}>
          <h3 className="text-sm font-medium">{t('home.speedChart')}</h3>
          <SpeedChart series={usage.seri} now={usage.simdi} names={usage.adlar} />
        </div>
        <div className={`${CARD} space-y-2`}>
          <h3 className="text-sm font-medium">{t('home.dailyChart')}</h3>
          <DailyChart days={usage.gunler} names={usage.adlar} />
        </div>
      </div>
    </section>
  );
}

export default function Home() {
  const { t } = useT();
  const [farm, setFarm] = useState(null);
  const [usage, setUsage] = useState(null);
  const [failed, setFailed] = useState({});

  const poll = (key, call, set) => () =>
    call().then(
      (r) => { set(r.data); setFailed((f) => ({ ...f, [key]: false })); },
      () => setFailed((f) => ({ ...f, [key]: true }))
    );
  usePoll(poll('farm', farmApi.status, setFarm), 4000);
  usePoll(poll('usage', usageApi.get, setUsage), 2000);

  return (
    <div className="home mx-auto max-w-5xl space-y-6">
      <h1 className="text-2xl font-bold">{t('home.title')}</h1>
      {(failed.farm || failed.usage) && (
        <div className="rounded-lg border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm">{t('home.err')}</div>
      )}
      <Resources />
      {(farm || !failed.farm) && (
        <>
          <MemoryBar memory={farm?.bellek} />
          <LoadedModels farm={farm} usage={usage} />
        </>
      )}
      {usage && <Charts usage={usage} />}
      <section className={`${CARD} space-y-3`}>
        <h2 className="text-lg font-semibold">{t('settings.api.title')}</h2>
        <ApiAddresses />
      </section>
    </div>
  );
}
