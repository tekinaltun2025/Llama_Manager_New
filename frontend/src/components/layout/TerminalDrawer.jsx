import { useEffect, useRef, useState } from 'react';
import { Terminal, ChevronUp, ChevronDown, Trash2, Download } from 'lucide-react';
import { useModelStore } from '@/store';
import { useT } from '@/lib/i18n';

function lineClass(line) {
  const l = line.toLowerCase();
  if (l.includes('error') || l.includes('failed') || l.includes('err ')) return 'text-red-400';
  if (l.includes('warn')) return 'text-yellow-400';
  if (l.startsWith('info') || l.includes(' info ')) return 'text-sky-400';
  if (l.includes('load') || l.includes('model')) return 'text-emerald-400';
  return 'text-neutral-300';
}

export default function TerminalDrawer() {
  const { activeProcesses } = useModelStore();
  const { t } = useT();
  const [open, setOpen] = useState(false);
  const [selected, setSelected] = useState('');
  const [lines, setLines] = useState([]);
  const [connected, setConnected] = useState(false);
  const [autoScroll, setAutoScroll] = useState(true);
  const logRef = useRef(null);
  const wsRef = useRef(null);

  // Otomatik model seçimi
  useEffect(() => {
    if (activeProcesses.length === 0) {
      setSelected('');
      return;
    }
    const names = activeProcesses.map((p) => p.model_name);
    if (!names.includes(selected)) setSelected(names[0]);
  }, [activeProcesses, selected]);

  // WS bağlantısı
  useEffect(() => {
    if (!open || !selected) return;
    setLines([]);
    const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
    const ws = new WebSocket(
      `${proto}//${window.location.host}/ws/logs/${encodeURIComponent(selected)}`,
    );
    wsRef.current = ws;

    ws.onopen = () => setConnected(true);
    ws.onclose = () => setConnected(false);
    ws.onerror = () => setConnected(false);
    ws.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        if (msg.type === 'log') {
          setLines((prev) => (prev.length > 2000 ? [...prev.slice(-1500), msg.line] : [...prev, msg.line]));
        } else if (msg.type === 'closed') {
          setConnected(false);
          setLines((prev) => [...prev, t('term.procClosed')]);
        } else if (msg.type === 'error') {
          setLines((prev) => [...prev, t('term.errorTag', { msg: msg.message })]);
        }
      } catch {
        /* ignore */
      }
    };

    return () => {
      try {
        ws.close();
      } catch {
        /* ignore */
      }
      wsRef.current = null;
    };
  }, [open, selected]);

  // Otomatik kaydırma
  useEffect(() => {
    if (autoScroll && logRef.current) {
      logRef.current.scrollTop = logRef.current.scrollHeight;
    }
  }, [lines, autoScroll]);

  const handleScroll = () => {
    const el = logRef.current;
    if (!el) return;
    const atBottom = el.scrollHeight - el.scrollTop - el.clientHeight < 40;
    setAutoScroll(atBottom);
  };

  const downloadLogs = () => {
    const blob = new Blob([lines.join('\n')], { type: 'text/plain' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = `${selected || 'log'}.log`;
    a.click();
    URL.revokeObjectURL(url);
  };

  return (
    <div className="flex-shrink-0 border-t border-border bg-[#0b0d10]">
      {/* Header */}
      <div className="flex items-center gap-3 px-3 h-9 text-xs">
        <button
          onClick={() => setOpen((v) => !v)}
          className="flex items-center gap-1.5 text-muted-foreground hover:text-foreground transition-colors"
        >
          <Terminal className="h-3.5 w-3.5" />
          <span className="font-medium">{t('term.title')}</span>
          {open ? <ChevronDown className="h-3.5 w-3.5" /> : <ChevronUp className="h-3.5 w-3.5" />}
        </button>

        {activeProcesses.length > 0 ? (
          <>
            <select
              value={selected}
              onChange={(e) => setSelected(e.target.value)}
              className="bg-transparent border border-border rounded px-1.5 py-0.5 text-xs text-foreground max-w-[220px]"
            >
              {activeProcesses.map((p) => {
                const name = p.model_name;
                return (
                  <option key={p.pid} value={name} className="bg-card">
                    {name.endsWith(` :${p.port}`) ? name : `${name} :${p.port}`}
                  </option>
                );
              })}
            </select>
            <span className="flex items-center gap-1 text-muted-foreground">
              <span
                className={`inline-block h-2 w-2 rounded-full ${
                  connected ? 'bg-emerald-400' : 'bg-neutral-500'
                }`}
              />
              {connected ? t('term.connected') : t('term.closed')}
            </span>
          </>
        ) : (
          <span className="text-muted-foreground">{t('term.noProcess')}</span>
        )}

        <div className="flex-1" />
        {open && (
          <>
            <span className="text-muted-foreground">{t('term.lines', { n: lines.length })}</span>
            <button
              onClick={downloadLogs}
              disabled={lines.length === 0}
              className="p-1 text-muted-foreground hover:text-foreground disabled:opacity-40"
              title={t('term.download')}
            >
              <Download className="h-3.5 w-3.5" />
            </button>
            <button
              onClick={() => setLines([])}
              disabled={lines.length === 0}
              className="p-1 text-muted-foreground hover:text-foreground disabled:opacity-40"
              title={t('term.clear')}
            >
              <Trash2 className="h-3.5 w-3.5" />
            </button>
          </>
        )}
      </div>

      {/* Panel */}
      {open && (
        <div
          ref={logRef}
          onScroll={handleScroll}
          className="h-64 overflow-y-auto px-3 py-2 font-mono text-[11px] leading-5 whitespace-pre-wrap break-all"
        >
          {lines.length === 0 ? (
            <div className="text-neutral-500">
              {selected ? t('term.waiting') : t('term.empty')}
            </div>
          ) : (
            lines.map((line, i) => (
              <div key={i} className={lineClass(line)}>
                {line || ' '}
              </div>
            ))
          )}
        </div>
      )}
    </div>
  );
}
