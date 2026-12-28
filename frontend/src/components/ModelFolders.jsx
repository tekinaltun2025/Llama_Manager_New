import { useState, useEffect, useRef, useCallback } from 'react';
import { ArrowUp, ChevronDown, ChevronRight, Folder, Loader2, X } from 'lucide-react';
import { modelFoldersApi } from '@/lib/api';
import { useT } from '@/lib/i18n';
import { errorText } from '@/lib/errors';

const BTN = 'rounded-lg border border-border px-3 py-1.5 text-sm hover:bg-secondary disabled:opacity-50';

// Klasör seçici: yalnızca alt klasörler listelenir
function Picker({ onClose, onAdd }) {
  const { t } = useT();
  const [dir, setDir] = useState(null);
  const [text, setText] = useState('');
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false);
  const [pending, setPending] = useState(false); // yanıt gelmeden görünen yol ile eklenecek yol ayrışmasın
  const last = useRef(0); // eski yanıt yenisinin üstüne yazmasın

  const open = async (path) => {
    const no = ++last.current;
    setError(null);
    setPending(true);
    try {
      const { data } = await modelFoldersApi.browse(path);
      if (no !== last.current) return;
      setDir(data);
      setText(data.path);
    } catch (e) {
      if (no === last.current) setError(e.response?.data?.detail || t('farm.errOp'));
    }
    if (no === last.current) setPending(false);
  };

  useEffect(() => {
    open();
  }, []);

  useEffect(() => {
    const onKey = (e) => e.key === 'Escape' && onClose();
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  const add = async () => {
    setBusy(true);
    setError(null);
    try {
      await onAdd(text);
      onClose();
    } catch (e) {
      setError(e.response?.data?.detail || t('farm.errOp'));
      setBusy(false);
    }
  };

  return (
    <div className="fixed inset-0 z-50 flex items-center justify-center bg-black/60 p-4">
      <div role="dialog" aria-modal="true" aria-label={t('farm.folders.add')} className="flex max-h-full w-full max-w-lg flex-col gap-3 rounded-xl border border-border bg-card p-5">
        <h3 className="font-semibold">{t('farm.folders.add')}</h3>
        <div className="flex gap-2">
          <button disabled={!dir?.parent} onClick={() => open(dir.parent)} className={BTN} title={t('farm.folders.up')} aria-label={t('farm.folders.up')}>
            <ArrowUp className="h-4 w-4" />
          </button>
          <input
            value={text}
            readOnly={pending}
            onChange={(e) => setText(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && open(text)}
            aria-label={t('farm.folders.path')}
            autoFocus
            className="min-w-0 flex-1 px-2 py-1.5 border rounded-md text-sm font-mono bg-input focus:outline-none focus:ring-2 focus:ring-primary disabled:opacity-50"
          />
        </div>
        <div className="flex flex-wrap gap-2">
          {dir?.places.map((p) => (
            <button key={p.path} onClick={() => open(p.path)} title={p.path} className={BTN}>{p.name}</button>
          ))}
        </div>
        <div className="h-64 min-h-24 overflow-auto rounded-md border border-border">
          {dir?.dirs.map((d) => (
            <button key={d.path} onClick={() => open(d.path)} className="flex w-full items-center gap-2 px-2 py-1.5 text-left text-sm hover:bg-secondary">
              <Folder className="h-4 w-4 shrink-0 text-muted-foreground" />
              <span className="break-all">{d.name}</span>
            </button>
          ))}
          {dir && !dir.dirs.length && <div className="px-2 py-1.5 text-sm text-muted-foreground">{t('farm.folders.noSub')}</div>}
        </div>
        {error && <div className="text-sm text-destructive">{errorText(error)}</div>}
        <div className="flex flex-wrap justify-end gap-2">
          <button onClick={onClose} className={BTN}>{t('common.cancel')}</button>
          <button disabled={busy || pending || !text.trim()} onClick={add} className={`${BTN} flex items-center gap-2`}>
            {busy && <Loader2 className="h-4 w-4 animate-spin" />}
            {t('farm.folders.addThis')}
          </button>
        </div>
      </div>
    </div>
  );
}

// Modellerin tarandığı klasörler; kapalıyken yalnızca klasör sayısı görünür
export default function ModelFolders({ onChange }) {
  const { t, lang } = useT();
  const [folders, setFolders] = useState(null);
  const [shown, setShown] = useState(false);
  const [picking, setPicking] = useState(false);
  const [error, setError] = useState(null);
  const [busy, setBusy] = useState(false); // kaldırma, süren taramayı bekleyebilir

  const load = useCallback(async () => {
    try {
      setFolders((await modelFoldersApi.list()).data.folders);
      setError(null);
    } catch {
      setError(t('farm.folders.err'));
    }
  }, [lang]);

  // İlk açılışta (sayı için) ve bölüm her açıldığında
  useEffect(() => {
    load();
  }, [load, shown]);

  // Tarama sürerken 3 sn'de, bölüm açıkken 15 sn'de bir yenile (çıkarılan disk görünsün)
  const scanning = !!folders?.some((f) => f.scanning);
  useEffect(() => {
    if (!scanning && !shown) return;
    const timer = setInterval(async () => {
      await load();
      if (scanning) onChange();
    }, scanning ? 3000 : 15000);
    return () => clearInterval(timer);
  }, [scanning, shown, load, onChange]);

  const apply = async (request) => {
    setBusy(true);
    try {
      setFolders((await request).data.folders);
      setError(null);
      onChange();
    } finally {
      setBusy(false);
    }
  };
  const run = (request) => apply(request).catch((e) => setError(e.response?.data?.detail || t('farm.errOp')));
  const close = useCallback(() => setPicking(false), []);

  return (
    <div className="rounded-xl border border-border bg-card">
      <button onClick={() => setShown(!shown)} aria-expanded={shown} className="flex w-full items-center gap-2 px-4 py-3 text-left text-sm font-semibold">
        {shown ? <ChevronDown className="h-4 w-4" /> : <ChevronRight className="h-4 w-4" />}
        {t('farm.folders.title')}
        {folders && <span className="font-normal text-muted-foreground">({folders.length})</span>}
        {scanning && <Loader2 className="h-3.5 w-3.5 animate-spin text-muted-foreground" />}
      </button>
      {shown && (
        <div className="space-y-3 border-t border-border p-4">
          {folders?.map((f) => (
            <div key={f.path} className="flex items-center gap-3">
              <div className="min-w-0 flex-1">
                <div className="break-all font-mono text-sm">{f.path}</div>
                <div className="flex items-center gap-1.5 text-xs text-muted-foreground">
                  {f.scanning && <Loader2 className="h-3 w-3 animate-spin" />}
                  {[
                    f.builtin && t('farm.folders.builtin'),
                    !f.exists ? t('farm.folders.missing') : f.scanning ? t('farm.folders.scanning') : f.models != null && t('farm.folders.count', { n: f.models }),
                  ].filter(Boolean).join(' · ')}
                </div>
              </div>
              {!f.builtin && (
                <button
                  disabled={busy}
                  onClick={() => window.confirm(`${f.path}\n\n${t('farm.folders.removeHint')}`) && run(modelFoldersApi.remove(f.path))}
                  title={t('farm.folders.remove')}
                  aria-label={t('farm.folders.remove')}
                  className={BTN}
                >
                  <X className="h-4 w-4" />
                </button>
              )}
            </div>
          ))}
          {error && <div className="text-sm text-destructive">{errorText(error)}</div>}
          <div className="flex flex-wrap gap-2">
            <button disabled={busy} onClick={() => setPicking(true)} className={BTN}>{t('farm.folders.add')}</button>
            <button disabled={busy} onClick={() => run(modelFoldersApi.rescan())} className={BTN}>{t('farm.folders.rescan')}</button>
          </div>
        </div>
      )}
      {picking && <Picker onClose={close} onAdd={(path) => apply(modelFoldersApi.add(path))} />}
    </div>
  );
}
