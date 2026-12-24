import { useEffect, useState } from 'react';
import { Check, Copy } from 'lucide-react';
import { chatApi } from '@/lib/api';
import { useT } from '@/lib/i18n';
import { usePoll } from '@/hooks/usePoll';

async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    // http üzerinden (yerel ağ) clipboard API yok
    const el = document.createElement('textarea');
    el.value = text;
    document.body.appendChild(el);
    el.select();
    document.execCommand('copy');
    el.remove();
  }
}

function Copyable({ text, title }) {
  const [done, setDone] = useState(false);
  const copy = async () => {
    await copyText(text);
    setDone(true);
    setTimeout(() => setDone(false), 1500);
  };
  return (
    <button onClick={copy} title={title} className="flex min-w-0 items-center gap-1.5 text-left font-mono text-xs hover:text-primary">
      <span className="min-w-0 break-all">{text}</span>
      {done ? <Check className="h-3.5 w-3.5 shrink-0 text-emerald-400" /> : <Copy className="h-3.5 w-3.5 shrink-0" />}
    </button>
  );
}

/** Bütün API adresleri: kapalı modeller de listelenir. */
export default function ApiAddresses() {
  const { t, lang } = useT();
  const [rows, setRows] = useState(null);
  const [failed, setFailed] = useState(false);

  const load = () =>
    chatApi.addresses().then((r) => { setRows(r.data); setFailed(false); }).catch(() => setFailed(true));
  usePoll(load, 5000);
  useEffect(() => { load(); }, [lang]); // adlar seçili dilde gelir

  return (
    <div className="space-y-3">
      <p className="text-sm text-muted-foreground">{t('settings.api.hint')} {t('settings.api.autostart')}</p>
      {failed && <div className="text-sm text-destructive">{t('settings.api.err')}</div>}
      <div className="divide-y divide-border">
        {rows?.map((r) => (
          <div key={r.id} className="grid items-center gap-x-4 gap-y-1 py-2 md:grid-cols-[1fr_1.4fr_1fr_auto]">
            <div className="min-w-0 text-sm [overflow-wrap:anywhere]">{r.ad}</div>
            <Copyable text={r.url} title={t('settings.api.copyUrl')} />
            {r.model ? <Copyable text={r.model} title={t('settings.api.copyModel')} /> : <span />}
            <span className={`w-fit rounded-full px-2 py-0.5 text-xs ${r.acik ? 'bg-emerald-500/15 text-emerald-400' : 'bg-secondary text-muted-foreground'}`}>
              {t(r.acik ? 'settings.api.on' : 'settings.api.off')}
            </span>
          </div>
        ))}
        <div className="grid items-center gap-x-4 gap-y-1 py-2 md:grid-cols-[1fr_1.4fr_1fr_auto]">
          <div className="text-sm">{t('settings.api.panel')}</div>
          <a href="/docs" target="_blank" rel="noreferrer" className="font-mono text-xs text-primary hover:underline">
            {window.location.origin}/docs
          </a>
        </div>
      </div>
    </div>
  );
}
