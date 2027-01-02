import { Fragment, useState, useEffect, useCallback } from 'react';
import { Play, Square, Loader2, Save } from 'lucide-react';
import { farmApi } from '@/lib/api';
import { useT } from '@/lib/i18n';
import ConnectButton from '@/components/ConnectButton';
import MemoryBar from '@/components/MemoryBar';
import ModelFolders from '@/components/ModelFolders';
import SpeechModels from '@/components/SpeechModels';
import { diskIcon, gibToGb } from '@/lib/utils';
import { errorText } from '@/lib/errors';

const DURUM = {
  acik: { etiket: 'farm.state.acik', sinif: 'bg-success-strong/15 text-success' },
  kapali: { etiket: 'farm.state.kapali', sinif: 'bg-secondary text-muted-foreground' },
  yukleniyor: { etiket: 'farm.state.yukleniyor', sinif: 'bg-warning-strong/15 text-warning' },
  hata: { etiket: 'farm.state.hata', sinif: 'bg-destructive/15 text-destructive' },
};

// Kart açılınca llama-swap'ta kapananlar (backend farm_defaults.json "swap_partners" ile aynı)
const SWAP_PARTNER = { standart: ['flash-next'], Fast: ['flash-next'], 'flash-next': ['standart', 'Fast'] };

// Kartın son kayıt satırları (hata nedenini görmek için)
function LogLink({ id }) {
  const { t } = useT();
  const [lines, setLines] = useState(null);
  const toggle = async () => {
    if (lines) return setLines(null);
    try {
      setLines((await farmApi.log(id)).data.satirlar);
    } catch {
      setLines([t('farm.logErr')]);
    }
  };
  return (
    <div>
      <button onClick={toggle} className="text-xs underline text-muted-foreground hover:text-foreground">
        {lines ? t('farm.hideLog') : t('farm.showLog')}
      </button>
      {lines && (
        <pre className="mt-2 max-h-48 overflow-auto rounded-md bg-secondary p-2 text-[11px] whitespace-pre-wrap">
          {lines.join('\n') || t('farm.logEmpty')}
        </pre>
      )}
    </div>
  );
}

// Tarayıcının çözebildiği her sesi 16 kHz tek kanal WAV'a çevirir (whisper-server WAV bekler)
async function toWav(file) {
  const ctx = new (window.AudioContext || window.webkitAudioContext)();
  let decoded;
  try {
    decoded = await ctx.decodeAudioData(await file.arrayBuffer());
  } finally {
    ctx.close();
  }
  const rate = 16000;
  const off = new OfflineAudioContext(1, Math.ceil(decoded.duration * rate), rate);
  const src = off.createBufferSource();
  src.buffer = decoded;
  src.connect(off.destination);
  src.start();
  const pcm = (await off.startRendering()).getChannelData(0);
  const v = new DataView(new ArrayBuffer(44 + pcm.length * 2));
  const str = (o, s) => [...s].forEach((c, i) => v.setUint8(o + i, c.charCodeAt(0)));
  str(0, 'RIFF'); v.setUint32(4, 36 + pcm.length * 2, true); str(8, 'WAVE'); str(12, 'fmt ');
  v.setUint32(16, 16, true); v.setUint16(20, 1, true); v.setUint16(22, 1, true); v.setUint32(24, rate, true);
  v.setUint32(28, rate * 2, true); v.setUint16(32, 2, true); v.setUint16(34, 16, true); str(36, 'data');
  v.setUint32(40, pcm.length * 2, true);
  pcm.forEach((x, i) => v.setInt16(44 + i * 2, Math.max(-1, Math.min(1, x)) * 0x7fff, true));
  return new File([v], 'audio.wav', { type: 'audio/wav' });
}

// Deneme kutusu: stt = ses dosyası -> yazı, tts = yazı -> ses, ocr = görsel -> yazı
function TryBox({ id, kind }) {
  const { t } = useT();
  const [text, setText] = useState('');
  const [out, setOut] = useState('');
  const [audio, setAudio] = useState(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState(null);

  const go = async (fn) => {
    setBusy(true);
    setErr(null);
    setOut('');
    try {
      await fn();
    } catch (e) {
      let d = e.response?.data;
      if (d instanceof Blob) {
        try {
          d = JSON.parse(await d.text());
        } catch {
          d = null;
        }
      }
      setErr(d?.detail || t('farm.errOp'));
    }
    setBusy(false);
  };

  const onFile = (e) => {
    const f = e.target.files?.[0];
    e.target.value = '';
    if (!f) return;
    go(async () => {
      const file = kind === 'stt' ? await toWav(f).catch(() => f) : f;
      setOut((await farmApi.tryFile(id, file)).data.text || '—');
    });
  };

  const speak = () =>
    go(async () => {
      const r = await farmApi.tryText(id, text);
      if (audio) URL.revokeObjectURL(audio);
      setAudio(URL.createObjectURL(r.data));
    });

  return (
    <div className="space-y-2 border-t border-border pt-3">
      <div className="flex items-center gap-2 text-xs font-medium">
        {t('farm.try.title')}
        {busy && <Loader2 className="h-3.5 w-3.5 animate-spin" />}
      </div>
      {kind === 'tts' ? (
        <div className="flex gap-2">
          <input
            value={text}
            maxLength={2000}
            onChange={(e) => setText(e.target.value)}
            placeholder={t('farm.try.textPh')}
            className="flex-1 px-2 py-1.5 border rounded-md text-sm bg-input focus:outline-none focus:ring-2 focus:ring-primary"
          />
          <button
            disabled={busy || !text.trim()}
            onClick={speak}
            className="rounded-lg border border-border px-3 py-1.5 text-sm hover:bg-secondary disabled:opacity-50"
          >
            {t('farm.try.speak')}
          </button>
        </div>
      ) : (
        <label className={`inline-block cursor-pointer rounded-lg border border-border px-3 py-1.5 text-sm hover:bg-secondary ${busy ? 'opacity-50 pointer-events-none' : ''}`}>
          <input type="file" accept={kind === 'ocr' ? 'image/*' : 'audio/*'} className="hidden" onChange={onFile} />
          {kind === 'ocr' ? t('farm.try.pickImage') : t('farm.try.pickAudio')}
        </label>
      )}
      {err && <div className="text-xs text-destructive">{errorText(err)}</div>}
      {out && <pre className="max-h-48 overflow-auto rounded-md bg-secondary p-2 text-xs whitespace-pre-wrap">{out}</pre>}
      {audio && <audio controls autoPlay src={audio} className="w-full" />}
    </div>
  );
}

export default function Farm() {
  const { t, lang } = useT();
  const [data, setData] = useState(null);
  const [error, setError] = useState(null);
  const [opError, setOpError] = useState(null);
  const [busy, setBusy] = useState(null);

  const refresh = useCallback(async () => {
    try {
      setData((await farmApi.status()).data);
      setError(null);
    } catch {
      setError(t('farm.errStatus'));
    }
  }, [lang]);

  useEffect(() => {
    refresh();
    const timer = setInterval(refresh, 3000);
    return () => clearInterval(timer);
  }, [refresh]);

  const run = async (key, fn) => {
    setBusy(key);
    setOpError(null);
    try {
      await fn();
    } catch (e) {
      setOpError(e.response?.data?.detail || t('farm.errOp'));
    }
    await refresh();
    setBusy(null);
  };

  const ask = (key, vars) => window.confirm(t(key, vars));
  const isOpen = (o) => o.durum === 'acik' || o.durum === 'yukleniyor';
  const stopOne = (name, key, fn) => ask('farm.confirmStop', { name }) && run(key, fn);

  // Açılışı çalışan bir modeli kapatacaksa sorulur
  const startOne = (o) => {
    const out = data.ogeler
      .filter((x) => SWAP_PARTNER[o.id]?.includes(x.id) && isOpen(x) && !x.runner_id)
      .map((x) => x.ad);
    if (out.length && !ask('farm.confirmEvict', { name: o.ad, list: out.join(', ') })) return;
    run(o.id, () => farmApi.start(o.id));
  };

  // Düzenler model kapatabilir: bir şey çalışırken önce sorulur
  const applyPreset = (p) => {
    const open = [...data.ogeler, data.npu, data.vllm, ...data.runner].filter((o) => o && isOpen(o)).map((o) => o.ad);
    const [key, note] = p.kayitli ? ['farm.confirmSaved', p.kayitli.join(', ')] : ['farm.confirmPreset', p.not];
    if (open.length && !ask(key, { name: p.baslik, note, list: open.join(', ') })) return;
    run(p.ad, () => farmApi.preset(p.ad));
  };

  const savePreset = (p) => {
    if (p.kayitli && !ask('farm.confirmOverwrite', { name: p.baslik })) return;
    run(`${p.ad}:save`, () => farmApi.savePreset(p.ad));
  };

  // "Açılışta çalıştır" kutusu; kombin seçiliyken kartlardaki işaret soluk görünür (yine tıklanır)
  const kombin = data?.duzenler?.find((p) => p.acilis);
  const acilisKutusu = (key, on, save, soluk) => (
    <label className={`flex items-center gap-2 text-xs text-muted-foreground ${soluk ? 'opacity-50' : ''}`} title={t('farm.atStartupHint')}>
      <input
        type="checkbox"
        checked={!!on}
        disabled={busy !== null}
        onChange={(e) => {
          const v = e.target.checked;
          run(`${key}:startup`, () => save(v));
        }}
        className="accent-primary"
      />
      {t('farm.atStartup')}
    </label>
  );

  // NPU ve Safetensors kartı: modeli kendi biriminde açılan kartlar (bileşen değil: 3 sn'lik yenilemede seçim kutusu kapanmasın)
  const birimKart = (n, setModel, noModel) => {
    if (!n) return null;
    const d = DURUM[n.durum] || DURUM.kapali;
    const acik = n.durum === 'acik' || n.durum === 'yukleniyor';
    const yok = !n.uygun || !n.model;
    return (
      <div data-state={n.durum} className="farm-card rounded-xl border border-border bg-card p-4 space-y-3">
        <div className="farm-head flex items-start justify-between gap-2">
          <div>
            <div className="font-semibold">{n.ad}</div>
            <div className="text-xs text-muted-foreground">{n.aciklama}</div>
            {yok && <div className="text-xs text-warning">{n.neden || t(noModel)}</div>}
            {n.hata && <div className="text-xs text-destructive">{errorText(n.hata)}</div>}
          </div>
          <span className={`shrink-0 rounded-pill px-2.5 py-0.5 text-xs font-medium ${d.sinif}`}>{t(d.etiket)}</span>
        </div>
        {n.model && (
          <select
            disabled={busy !== null || acik}
            title={acik ? t('farm.npu.stopFirst') : undefined}
            value={n.model}
            onChange={(e) => run(n.id, () => setModel(e.target.value))}
            className="farm-model w-full px-2 py-1.5 border rounded-md text-sm bg-input focus:outline-none focus:ring-2 focus:ring-primary disabled:opacity-50"
          >
            {/* NPU ad listesi, Safetensors {ad, harici} gönderir */}
            {n.modeller.map((x) => {
              const m = typeof x === 'string' ? { ad: x } : x;
              return <option key={m.ad} value={m.ad}>{diskIcon(!!m.harici)} {m.ad}</option>;
            })}
          </select>
        )}
        {acik && <div className="text-xs text-muted-foreground font-mono">{t('farm.npu.address', { url: n.adres })}</div>}
        <div className="farm-auto">
          {acilisKutusu(n.id, n.acilis, (v) => farmApi.startupCard(n.id, v), !!kombin)}
        </div>
        <div className="farm-foot flex items-center justify-between">
          <span className="text-xs text-muted-foreground font-mono">{n.bellek_gb != null ? `${gibToGb(n.bellek_gb)} GB` : ''}</span>
          <div className="flex items-center gap-2">
            {n.durum === 'acik' && n.model && <ConnectButton source={n.id} model={n.model} />}
            <button
              disabled={busy !== null || (yok && !acik)}
              onClick={() => (acik ? stopOne(n.ad, n.id, () => farmApi.stop(n.id)) : run(n.id, () => farmApi.start(n.id)))}
              className="flex items-center gap-2 rounded-lg border border-border px-3 py-1.5 text-sm hover:bg-secondary disabled:opacity-50"
            >
              {busy === n.id ? <Loader2 className="h-4 w-4 animate-spin" /> : acik ? <Square className="h-4 w-4" /> : <Play className="h-4 w-4" />}
              {acik ? t('common.stop') : t('common.start')}
            </button>
          </div>
        </div>
        {n.durum === 'hata' && <LogLink id={n.id} />}
      </div>
    );
  };
  // NPU ve Safetensors kartları ikinci modelin altında durur; o kart yoksa en sonda
  const ikinci = data?.ogeler.findIndex((o) => o.id === 'flash-next') ?? -1;
  const npuSira = ikinci < 0 ? (data?.ogeler.length ?? 0) - 1 : ikinci;

  return (
    <div className="farm p-6 space-y-6 max-w-5xl mx-auto">
      <h1 className="text-2xl font-bold">{t('farm.title')}</h1>

      {(opError || error) && (
        <div className="rounded-lg border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm">{errorText(opError || error)}</div>
      )}
      {data?.tanim_hatasi && (
        <div className="rounded-lg border border-warning-strong/40 bg-warning-strong/10 px-3 py-2 text-sm">{data.tanim_hatasi}</div>
      )}
      {data?.acilis_hatasi && (
        <div className="rounded-lg border border-warning-strong/40 bg-warning-strong/10 px-3 py-2 text-sm break-words">{data.acilis_hatasi}</div>
      )}

      <MemoryBar memory={data?.bellek} />

      <ModelFolders onChange={refresh} />
      <p className="text-xs text-muted-foreground">{diskIcon(false)} {t('disk.local')}, {diskIcon(true)} {t('disk.external')}</p>

      <div className="grid grid-cols-2 lg:grid-cols-4 gap-3">
        {data?.duzenler?.map((p) =>
          p.kaydedilebilir ? (
            <div key={p.ad} className="flex flex-col gap-3 rounded-xl border border-border bg-card p-4">
              <div>
                <div className="font-semibold">{p.baslik}</div>
                {p.kayitli ? (
                  <ul className="mt-1 text-xs text-muted-foreground break-words">
                    {p.kayitli.map((k) => <li key={k}>{k}</li>)}
                  </ul>
                ) : (
                  <div className="text-xs text-muted-foreground mt-1">{p.not}</div>
                )}
              </div>
              <div className="mt-auto flex flex-wrap gap-2">
                <button
                  disabled={busy !== null}
                  onClick={() => savePreset(p)}
                  className="flex items-center gap-2 rounded-lg border border-border px-3 py-1.5 text-sm hover:bg-secondary disabled:opacity-50"
                >
                  {busy === `${p.ad}:save` ? <Loader2 className="h-4 w-4 animate-spin" /> : <Save className="h-4 w-4" />}
                  {t('farm.savePreset')}
                </button>
                <button
                  disabled={busy !== null}
                  onClick={() => applyPreset(p)}
                  className="flex items-center gap-2 rounded-lg border border-border px-3 py-1.5 text-sm hover:bg-secondary disabled:opacity-50"
                >
                  {busy === p.ad ? <Loader2 className="h-4 w-4 animate-spin" /> : <Play className="h-4 w-4" />}
                  {t('common.start')}
                </button>
              </div>
              {acilisKutusu(p.ad, p.acilis, (v) => farmApi.startupPreset(p.ad, v))}
            </div>
          ) : (
            <button
              key={p.ad}
              disabled={busy !== null}
              onClick={() => applyPreset(p)}
              className="rounded-xl border border-border bg-card p-4 text-left hover:bg-secondary disabled:opacity-50 transition-colors"
            >
              <div className="flex items-center gap-2 font-semibold">
                {busy === p.ad && <Loader2 className="h-4 w-4 animate-spin" />}
                {p.baslik}
              </div>
              <div className="text-xs text-muted-foreground mt-1">{p.not}</div>
            </button>
          ),
        )}
      </div>

      {kombin && [...data.ogeler, data.npu, data.vllm].some((o) => o?.acilis) && (
        <p className="text-xs text-muted-foreground">{t('farm.atStartupPreset', { name: kombin.baslik })}</p>
      )}
      <div className="farm-list grid gap-3 md:grid-cols-2">
        {data?.ogeler.map((o, i) => {
          const d = DURUM[o.durum] || DURUM.kapali;
          const acik = o.durum === 'acik' || o.durum === 'yukleniyor';
          const gufo = 'hazirlanan' in o;
          const modeller = (gufo ? data.gufo_modeller : o.tur === 'stt' ? data.stt_modeller : data.modeller) || [];
          return (
            <Fragment key={o.id}>
            <div data-state={o.durum} className="farm-card rounded-xl border border-border bg-card p-4 space-y-3">
              <div className="farm-head flex items-start justify-between gap-2">
                <div>
                  <div className="font-semibold">{o.ad}</div>
                  <div className="text-xs text-muted-foreground">{o.aciklama}</div>
                  {o.runner_acik && <div className="text-xs text-warning">{t('farm.openInRunner')}{o.runner_port ? ` (${t('farm.port', { port: o.runner_port })})` : ''}</div>}
                  {o.hata && <div className="text-xs text-destructive">{errorText(o.hata)}</div>}
                  {o.hazirlanan && (
                    <div className="flex items-center gap-1.5 text-xs text-warning">
                      <Loader2 className="h-3 w-3 shrink-0 animate-spin" />
                      {t('farm.gufo.preparing', { name: o.hazirlanan })}
                    </div>
                  )}
                </div>
                <span className={`shrink-0 rounded-pill px-2.5 py-0.5 text-xs font-medium ${d.sinif}`}>
                  {t(d.etiket)}
                </span>
              </div>
              {o.model && o.sabit && (
                <div className="farm-model truncate text-sm" title={o.model}>{o.model.replace(/(-\d{5}-of-\d{5})?\.gguf$/, '')}</div>
              )}
              {(o.model || gufo) && !o.sabit && (
                <select
                  disabled={busy !== null || !!o.hazirlanan}
                  value={o.model || ''}
                  onChange={(e) => {
                    const file = e.target.value;
                    if (acik && !ask('farm.confirmModel', { name: o.ad })) return;
                    run(o.id, () => farmApi.setModel(o.id, file));
                  }}
                  className="farm-model w-full px-2 py-1.5 border rounded-md text-sm bg-input focus:outline-none focus:ring-2 focus:ring-primary disabled:opacity-50"
                >
                  {!modeller.some((m) => m.dosya === o.model) && (
                    <option value={o.model || ''} disabled>
                      {!o.model ? t(modeller.length ? 'farm.gufo.pick' : 'farm.gufo.none') : t('farm.fileMissing', { name: o.model.replace(/(-\d{5}-of-\d{5})?\.(gguf|bin)$/, '') })}
                    </option>
                  )}
                  {modeller.map((m) => (
                    <option key={m.dosya} value={m.dosya}>{diskIcon(m.harici)} {m.ad}</option>
                  ))}
                </select>
              )}
              <div className="farm-auto space-y-1">
                {o.otomatik != null && (
                  <label className="flex items-center gap-2 text-xs text-muted-foreground" title={t('farm.autoRestartHint')}>
                    <input
                      type="checkbox"
                      checked={o.otomatik}
                      disabled={busy !== null}
                      onChange={(e) => {
                        const on = e.target.checked;
                        run(`${o.id}:auto`, () => farmApi.autoRestart(o.id, on));
                      }}
                      className="accent-primary"
                    />
                    {t('farm.autoRestart')}
                  </label>
                )}
                {acilisKutusu(o.id, o.acilis, (v) => farmApi.startupCard(o.id, v), !!kombin)}
              </div>
              <div className="farm-foot flex items-center justify-between">
                <span className="text-xs text-muted-foreground font-mono">
                  {o.bellek_gb != null
                    ? `${gibToGb(o.bellek_gb)} GB`
                    : !acik && o.tahmin_gb != null ? t('farm.estimate', { gb: gibToGb(o.tahmin_gb) }) : ''}
                </span>
                <div className="flex items-center gap-2">
                  {/* Arayüz yalnızca bu makineyi dinler; başka cihazda bağlantı çalışmaz */}
                  {o.url && ['localhost', '127.0.0.1'].includes(window.location.hostname) && (
                    <a
                      href={o.url}
                      target="_blank"
                      rel="noreferrer"
                      className="rounded-lg border border-border px-3 py-1.5 text-sm hover:bg-secondary"
                    >
                      {t('farm.openUi')}
                    </a>
                  )}
                  {o.tur === 'model' && o.durum === 'acik' && (
                    <ConnectButton source={o.runner_id ? 'runner' : 'farm'} model={o.runner_id || o.id} />
                  )}
                  <button
                    disabled={busy !== null}
                    onClick={() => (acik ? stopOne(o.ad, o.id, () => farmApi.stop(o.id)) : startOne(o))}
                    className="flex items-center gap-2 rounded-lg border border-border px-3 py-1.5 text-sm hover:bg-secondary disabled:opacity-50"
                  >
                    {busy === o.id ? (
                      <Loader2 className="h-4 w-4 animate-spin" />
                    ) : acik ? (
                      <Square className="h-4 w-4" />
                    ) : (
                      <Play className="h-4 w-4" />
                    )}
                    {acik ? t('common.stop') : t('common.start')}
                  </button>
                </div>
              </div>
              {o.durum === 'hata' && <LogLink id={o.id} />}
              {o.dene && <TryBox id={o.id} kind={o.dene} />}
            </div>
            {i === npuSira && birimKart(data.npu, farmApi.npuModel, 'farm.npu.noModel')}
            {i === npuSira && birimKart(data.vllm, farmApi.vllmModel, 'farm.vllm.noModel')}
            </Fragment>
          );
        })}
      </div>

      {data?.runner?.length > 0 && (
        <div className="space-y-3">
          <h2 className="text-lg font-semibold">{t('farm.runnerRunning')}</h2>
          {data.runner.map((r) => (
            <div key={r.id} className="flex items-center justify-between rounded-xl border border-border bg-card p-4">
              <div>
                <div className="font-semibold">{r.ad}</div>
                <div className="text-xs text-muted-foreground font-mono">
                  {t('farm.portLabel', { port: r.port })}{r.bellek_gb != null ? ` · ${gibToGb(r.bellek_gb)} GB` : ''}
                </div>
              </div>
              <button
                disabled={busy !== null}
                onClick={() => stopOne(r.ad, r.id, () => farmApi.runnerStop(r.id))}
                className="flex items-center gap-2 rounded-lg border border-border px-3 py-1.5 text-sm hover:bg-secondary disabled:opacity-50"
              >
                {busy === r.id ? <Loader2 className="h-4 w-4 animate-spin" /> : <Square className="h-4 w-4" />}
                {t('common.stop')}
              </button>
            </div>
          ))}
        </div>
      )}

      <SpeechModels />
    </div>
  );
}
