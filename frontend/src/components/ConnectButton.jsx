import { useRef, useState } from 'react';
import { Link2 } from 'lucide-react';
import { chatApi } from '@/lib/api';
import { useT } from '@/lib/i18n';

/** Çalışan bir modele başka uygulamadan bağlanma bilgisi: base URL, model adı, curl örneği. */
export default function ConnectButton({ source, model }) {
  const { t } = useT();
  const [open, setOpen] = useState(false);
  const [info, setInfo] = useState(null);
  const [copied, setCopied] = useState(false);
  const area = useRef(null);

  const toggle = async () => {
    if (open) return setOpen(false);
    setOpen(true);
    setInfo(null);
    try {
      const r = await chatApi.connect();
      setInfo(r.data.find((x) => x.source === source && x.model === model) || false);
    } catch {
      setInfo(false);
    }
  };

  // POSIX kabuğu için tek tırnak içinde; gövdedeki ' karakteri '\'' olur
  const body = info
    ? JSON.stringify({ model: info.model, messages: [{ role: 'user', content: 'Hello' }] }).replace(/'/g, "'\\''")
    : '';
  const curl = info
    ? `curl ${info.base_url}/chat/completions \\\n  -H "Content-Type: application/json" \\\n  -d '${body}'`
    : '';

  const copy = async () => {
    try {
      await navigator.clipboard.writeText(curl);
    } catch {
      // http üzerinden (yerel ağ) clipboard API yok: metni seçip kopyala
      area.current?.select();
      document.execCommand('copy');
    }
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  };

  return (
    <div className="relative">
      <button
        onClick={toggle}
        className="flex items-center gap-1.5 rounded-lg border border-border px-3 py-1.5 text-sm hover:bg-secondary"
      >
        <Link2 className="h-4 w-4" /> {t('connect.button')}
      </button>
      {open && (
        <div className="absolute right-0 z-20 mt-2 w-96 max-w-[90vw] space-y-2 rounded-lg border border-border bg-card p-3 text-xs shadow-lg">
          {info === null && <div className="text-muted-foreground">{t('common.loading')}</div>}
          {info === false && <div className="text-muted-foreground">{t('connect.notRunning')}</div>}
          {info && (
            <>
              <div>
                <div className="text-muted-foreground">{t('connect.baseUrl')}</div>
                <div className="font-mono break-all">{info.base_url}</div>
              </div>
              <div>
                <div className="text-muted-foreground">{t('connect.model')}</div>
                <div className="font-mono break-all">{info.model}</div>
              </div>
              {info.local_only && <div className="text-amber-400">{t('connect.localOnly')}</div>}
              <textarea
                ref={area}
                readOnly
                value={curl}
                rows={4}
                onFocus={(e) => e.target.select()}
                className="w-full rounded-md border border-border bg-secondary/40 p-2 font-mono text-[11px]"
              />
              <button onClick={copy} className="rounded-md border border-border px-2 py-1 hover:bg-secondary">
                {copied ? t('connect.copied') : t('connect.copy')}
              </button>
            </>
          )}
        </div>
      )}
    </div>
  );
}
