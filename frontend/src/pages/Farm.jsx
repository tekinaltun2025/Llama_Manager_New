import { useState, useEffect, useCallback } from 'react';
import { Play, Square, Loader2, AlertTriangle } from 'lucide-react';
import { farmApi } from '@/lib/api';

const PRESETS = [
  { ad: 'gunluk', baslik: 'Günlük', not: 'Ana model ve arama açık' },
  { ad: 'derin', baslik: 'Derin inceleme', not: 'Derin model açık' },
  { ad: 'medya', baslik: 'Medya modu', not: 'Görsel ve video açık' },
  { ad: 'kapat', baslik: 'Hepsini kapat', not: 'Ses servisleri kalır' },
];

const RENKLER = ['bg-secondary', 'bg-slate-500', 'bg-sky-500', 'bg-emerald-500', 'bg-amber-500', 'bg-violet-500', 'bg-rose-500', 'bg-teal-500'];

const DURUM = {
  acik: { etiket: 'Açık', sinif: 'bg-emerald-500/15 text-emerald-400' },
  kapali: { etiket: 'Kapalı', sinif: 'bg-secondary text-muted-foreground' },
  yukleniyor: { etiket: 'Yükleniyor', sinif: 'bg-amber-500/15 text-amber-400' },
};

export default function Farm() {
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [opError, setOpError] = useState(null);
  const [busy, setBusy] = useState(null);

  const refresh = useCallback(async () => {
    try {
      setData((await farmApi.status()).data);
      setError(null);
    } catch {
      setError('Çiftlik durumu okunamadı.');
    }
  }, []);

  useEffect(() => {
    refresh();
    const t = setInterval(refresh, 3000);
    return () => clearInterval(t);
  }, [refresh]);

  const run = async (key, fn) => {
    setBusy(key);
    setOpError(null);
    try {
      await fn();
    } catch (e) {
      setOpError(e.response?.data?.detail || 'İşlem yapılamadı.');
    }
    await refresh();
    setBusy(null);
  };

  const mem = data?.bellek;
  const yuzde = mem?.toplam_gb ? Math.round((mem.kullanilan_gb / mem.toplam_gb) * 100) : 0;
  const yuksek = yuzde > 85;
  const dilimler = mem?.dilimler || [];
  const toplamDilim = dilimler.reduce((t, d) => t + d.gb, 0) || 1;
  const renk = (d, i) => (d.ad === 'Boş' ? RENKLER[0] : RENKLER[1 + (i % (RENKLER.length - 1))]);

  return (
    <div className="p-6 space-y-6 max-w-5xl mx-auto">
      <h1 className="text-2xl font-bold">Çiftlik</h1>

      {(opError || error) && (
        <div className="rounded-lg border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm">{opError || error}</div>
      )}

      <div className="rounded-xl border border-border bg-card p-5 space-y-2">
        <div className="flex justify-between text-sm">
          <span className="text-muted-foreground">Bellek</span>
          <span className="font-mono">
            {mem?.kullanilan_gb ?? '–'} / {mem?.toplam_gb ?? '–'} GB (%{yuzde})
          </span>
        </div>
        <div className="flex h-4 rounded-full bg-secondary overflow-hidden">
          {dilimler.map((d, i) => (
            <div
              key={d.ad}
              title={`${d.ad} · ${d.gb} GB`}
              className={renk(d, i)}
              style={{ width: `${(d.gb / toplamDilim) * 100}%` }}
            />
          ))}
        </div>
        <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground">
          {dilimler.map((d, i) => (
            <span key={d.ad} className="flex items-center gap-1.5">
              <span className={`h-2.5 w-2.5 rounded-sm ${renk(d, i)}`} />
              {d.ad} · {d.gb} GB
            </span>
          ))}
        </div>
        {yuksek && (
          <div className="flex items-center gap-2 text-sm text-destructive">
            <AlertTriangle className="h-4 w-4" />
            Bellek dolmak üzere. Kullanmadığınız servisleri durdurun.
          </div>
        )}
      </div>

      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
        {PRESETS.map((p) => (
          <button
            key={p.ad}
            disabled={busy !== null}
            onClick={() => run(p.ad, () => farmApi.preset(p.ad))}
            className="rounded-xl border border-border bg-card p-4 text-left hover:bg-secondary disabled:opacity-50 transition-colors"
          >
            <div className="flex items-center gap-2 font-semibold">
              {busy === p.ad && <Loader2 className="h-4 w-4 animate-spin" />}
              {p.baslik}
            </div>
            <div className="text-xs text-muted-foreground mt-1">{p.not}</div>
          </button>
        ))}
      </div>

      <div className="grid gap-3 md:grid-cols-2">
        {data?.ogeler.map((o) => {
          const d = DURUM[o.durum] || DURUM.kapali;
          const acik = o.durum !== 'kapali';
          return (
            <div key={o.id} className="rounded-xl border border-border bg-card p-4 space-y-3">
              <div className="flex items-start justify-between gap-2">
                <div>
                  <div className="font-semibold">{o.ad}</div>
                  <div className="text-xs text-muted-foreground">{o.aciklama}</div>
                  {o.runner_acik && <div className="text-xs text-amber-400">Runner Control'de açık{o.runner_port ? ` (port ${o.runner_port})` : ''}</div>}
                </div>
                <span className={`shrink-0 rounded-full px-2.5 py-0.5 text-xs font-medium ${d.sinif}`}>
                  {d.etiket}
                </span>
              </div>
              {o.model && (
                <select
                  disabled={busy !== null}
                  value={o.model}
                  onChange={(e) => run(o.id, () => farmApi.setModel(o.id, e.target.value))}
                  className="w-full px-2 py-1.5 border rounded-md text-sm bg-input focus:outline-none focus:ring-2 focus:ring-primary disabled:opacity-50"
                >
                  {!(o.tur === 'stt' ? data.stt_modeller : data.modeller).some((m) => m.dosya === o.model) && (
                    <option value={o.model} disabled>
                      ({o.model.replace(/(-\d{5}-of-\d{5})?\.(gguf|bin)$/, '')}, dosya yok)
                    </option>
                  )}
                  {(o.tur === 'stt' ? data.stt_modeller : data.modeller).map((m) => (
                    <option key={m.dosya} value={m.dosya}>{m.ad}</option>
                  ))}
                </select>
              )}
              <div className="flex items-center justify-between">
                <span className="text-xs text-muted-foreground font-mono">
                  {o.bellek_gb != null ? `${o.bellek_gb} GB` : ''}
                </span>
                <button
                  disabled={busy !== null}
                  onClick={() => run(o.id, () => (acik ? farmApi.stop(o.id) : farmApi.start(o.id)))}
                  className="flex items-center gap-2 rounded-lg border border-border px-3 py-1.5 text-sm hover:bg-secondary disabled:opacity-50"
                >
                  {busy === o.id ? (
                    <Loader2 className="h-4 w-4 animate-spin" />
                  ) : acik ? (
                    <Square className="h-4 w-4" />
                  ) : (
                    <Play className="h-4 w-4" />
                  )}
                  {acik ? 'Durdur' : 'Başlat'}
                </button>
              </div>
            </div>
          );
        })}
      </div>

      {data?.runner?.length > 0 && (
        <div className="space-y-3">
          <h2 className="text-lg font-semibold">Runner Control'de çalışanlar</h2>
          {data.runner.map((r) => (
            <div key={r.id} className="flex items-center justify-between rounded-xl border border-border bg-card p-4">
              <div>
                <div className="font-semibold">{r.ad}</div>
                <div className="text-xs text-muted-foreground font-mono">
                  Port {r.port}{r.bellek_gb != null ? ` · ${r.bellek_gb} GB` : ''}
                </div>
              </div>
              <button
                disabled={busy !== null}
                onClick={() => run(r.id, () => farmApi.runnerStop(r.id))}
                className="flex items-center gap-2 rounded-lg border border-border px-3 py-1.5 text-sm hover:bg-secondary disabled:opacity-50"
              >
                {busy === r.id ? <Loader2 className="h-4 w-4 animate-spin" /> : <Square className="h-4 w-4" />}
                Durdur
              </button>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}
