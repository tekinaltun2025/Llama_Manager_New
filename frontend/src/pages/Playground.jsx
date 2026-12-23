import { useState, useRef, useEffect, useCallback } from 'react';
import {
  Send,
  Square,
  Trash2,
  MessageSquare,
  Loader2,
  Cpu,
  ThermometerSun,
  ChevronDown,
} from 'lucide-react';
import { chatApi } from '@/lib/api';
import { useT, getLang } from '@/lib/i18n';

function Bubble({ role, content, reasoning, stats }) {
  const { t } = useT();
  const isUser = role === 'user';
  const [showThinking, setShowThinking] = useState(false);
  return (
    <div className={`flex ${isUser ? 'justify-end' : 'justify-start'}`}>
      <div
        className={`max-w-[85%] rounded-2xl px-4 py-2.5 text-sm whitespace-pre-wrap break-words ${
          isUser
            ? 'bg-primary text-primary-foreground rounded-br-sm'
            : 'bg-secondary/60 text-foreground rounded-bl-sm border border-border'
        }`}
      >
        {!isUser && reasoning && (
          <div className="mb-2">
            <button
              onClick={() => setShowThinking((v) => !v)}
              className="flex items-center gap-1 text-[11px] text-muted-foreground hover:text-foreground"
            >
              <ChevronDown
                className={`w-3 h-3 transition-transform ${showThinking ? '' : '-rotate-90'}`}
              />
              {t('pg.thinking', { n: reasoning.length })}
            </button>
            {showThinking && (
              <pre className="mt-1 max-h-56 overflow-auto whitespace-pre-wrap break-words rounded-md border border-border/60 bg-background/40 p-2 text-[11px] leading-relaxed text-muted-foreground font-mono">
                {reasoning}
              </pre>
            )}
          </div>
        )}
        {content || (!reasoning ? <span className="opacity-50">…</span> : null)}
        {stats && (
          <div className="mt-1.5 text-[10px] opacity-60 font-mono">{stats}</div>
        )}
      </div>
    </div>
  );
}

export default function Playground() {
  const { t } = useT();
  const [targets, setTargets] = useState([]); // Runner + çiftlik + NPU: şu an sohbet edilebilenler
  const [modelName, setModelName] = useState(''); // seçili hedefin id'si: "kaynak:model"
  const [messages, setMessages] = useState([]);
  const [input, setInput] = useState('');
  const [streaming, setStreaming] = useState(false);
  const [error, setError] = useState(null);
  const [showParams, setShowParams] = useState(false);

  const [temperature, setTemperature] = useState(0.8);
  const [nPredict, setNPredict] = useState(1024);
  const [systemPrompt, setSystemPrompt] = useState('');
  // Reasoning modelleri (Qwen3.5 vb.) varsayılan olarak düşünür; kapatınca
  // yanıt çok daha hızlı gelir (chat_template_kwargs.enable_thinking).
  const [thinking, setThinking] = useState(true);

  const abortRef = useRef(null);
  const scrollRef = useRef(null);

  useEffect(() => {
    const load = () => chatApi.targets().then((r) => setTargets(r.data)).catch(() => {});
    load();
    const id = setInterval(load, 5000);
    return () => clearInterval(id);
  }, []);

  const autoPicked = useRef(false);
  useEffect(() => {
    // ilk listede ilk modeli seç; sonra seçili model kaybolursa başka modele geçme, seçimi boşalt
    if (!modelName && !autoPicked.current && targets.length) {
      autoPicked.current = true;
      setModelName(targets[0].id);
    } else if (modelName && !targets.some((x) => x.id === modelName)) {
      setModelName('');
      setError(t('pg.targetGone'));
    }
  }, [targets]);

  useEffect(() => {
    const el = scrollRef.current;
    if (el) el.scrollTop = el.scrollHeight;
  }, [messages]);

  const stop = useCallback(() => {
    abortRef.current?.abort();
    abortRef.current = null;
    setStreaming(false);
  }, []);

  const send = async () => {
    const text = input.trim();
    const target = targets.find((x) => x.id === modelName);
    if (!text || !target || streaming) return;

    setError(null);
    setInput('');
    const history = [...messages, { role: 'user', content: text }];
    setMessages([...history, { role: 'assistant', content: '' }]);
    setStreaming(true);

    const controller = new AbortController();
    abortRef.current = controller;

    const t0 = performance.now();
    let tokens = 0;
    let acc = '';
    let thoughtAcc = '';

    const msgs = [];
    if (systemPrompt.trim()) msgs.push({ role: 'system', content: systemPrompt.trim() });
    for (const m of history) msgs.push({ role: m.role, content: m.content });

    try {
      const res = await fetch('/api/chat/', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', 'X-Lang': getLang() },
        body: JSON.stringify({
          model_name: target.model,
          source: target.source,
          messages: msgs,
          stream: true,
          temperature: parseFloat(temperature),
          n_predict: parseInt(nPredict),
          think: thinking,
        }),
        signal: controller.signal,
      });

      if (!res.ok) {
        const detail = await res.text();
        let msg = detail;
        try { msg = JSON.parse(detail).detail || detail; } catch { /* düz metin */ }
        throw new Error(msg || `HTTP ${res.status}`);
      }

      const reader = res.body.getReader();
      const decoder = new TextDecoder();
      let buffer = '';

      while (true) {
        const { done, value } = await reader.read();
        if (done) break;
        buffer += decoder.decode(value, { stream: true });

        const lines = buffer.split('\n');
        buffer = lines.pop() || '';

        for (const raw of lines) {
          const line = raw.trim();
          if (!line.startsWith('data:')) continue;
          const payload = line.slice(5).trim();
          if (payload === '[DONE]') continue;
          try {
            const obj = JSON.parse(payload);
            // OpenAI uyumlu akış: choices[0].delta.{content,reasoning_content}
            const delta = obj.choices?.[0]?.delta || {};
            const piece = delta.content || '';
            const thought = delta.reasoning_content || '';
            if (piece) {
              acc += piece;
              tokens += 1;
            }
            if (thought) {
              thoughtAcc += thought;
              tokens += 1;
            }
            if (piece || thought) {
              setMessages((prev) => {
                const next = [...prev];
                next[next.length - 1] = {
                  role: 'assistant',
                  content: acc,
                  reasoning: thoughtAcc,
                };
                return next;
              });
            }
          } catch {
            /* parça henüz tam JSON değil */
          }
        }
      }

      const secs = (performance.now() - t0) / 1000;
      const tps = secs > 0 ? (tokens / secs).toFixed(1) : '—';
      setMessages((prev) => {
        const next = [...prev];
        next[next.length - 1] = {
          role: 'assistant',
          // Düşünme izi akümülatörden gelir; `thinking` onay kutusunun durumu.
          content: acc || (thoughtAcc ? '' : t('pg.emptyReply')),
          reasoning: thoughtAcc,
          stats: `${tokens} token · ${tps} t/s · ${secs.toFixed(1)}s`,
        };
        return next;
      });
    } catch (e) {
      if (e.name === 'AbortError') {
        setMessages((prev) => {
          const next = [...prev];
          const last = next[next.length - 1];
          next[next.length - 1] = {
            ...last,
            content: (last.content || '') + '\n\n' + t('pg.stoppedByUser'),
          };
          return next;
        });
      } else {
        setError(e.message || t('pg.unknownError'));
        setMessages((prev) => {
          const next = [...prev];
          next[next.length - 1] = {
            role: 'assistant',
            content: `⚠️ ${e.message || t('pg.error')}`,
          };
          return next;
        });
      }
    } finally {
      setStreaming(false);
      abortRef.current = null;
    }
  };

  const onKeyDown = (e) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      if (streaming) stop();
      else send();
    }
  };

  return (
    <div className="flex flex-col h-[calc(100vh-8rem)] gap-3">
      {/* Üst bar */}
      <div className="flex items-center gap-3 flex-wrap">
        <div className="flex items-center gap-2">
          <MessageSquare className="w-5 h-5 text-primary" />
          <h1 className="text-xl font-semibold">Playground</h1>
        </div>

        <div className="flex items-center gap-2 ml-auto flex-wrap">
          <div className="relative">
            <select
              value={modelName}
              onChange={(e) => { setModelName(e.target.value); setError(null); }}
              className="appearance-none rounded-lg border border-border bg-card pl-9 pr-8 py-2 text-sm font-mono min-w-[16rem]"
            >
              <option value="">{t('pg.selectRunning')}</option>
              {targets.map((x) => (
                <option key={x.id} value={x.id}>
                  {x.label} · {t('pg.src.' + x.source)}
                </option>
              ))}
            </select>
            <Cpu className="w-4 h-4 absolute left-3 top-1/2 -translate-y-1/2 text-muted-foreground pointer-events-none" />
            <ChevronDown className="w-4 h-4 absolute right-2.5 top-1/2 -translate-y-1/2 text-muted-foreground pointer-events-none" />
          </div>

          <button
            onClick={() => setShowParams((v) => !v)}
            className={`flex items-center gap-1.5 rounded-lg border px-3 py-2 text-sm ${
              showParams ? 'border-primary text-primary' : 'border-border hover:bg-secondary'
            }`}
          >
            <ThermometerSun className="w-4 h-4" /> {t('pg.params')}
          </button>

          <button
            onClick={() => setMessages([])}
            className="flex items-center gap-1.5 rounded-lg border border-border px-3 py-2 text-sm hover:bg-secondary"
          >
            <Trash2 className="w-4 h-4" /> {t('term.clear')}
          </button>
        </div>
      </div>

      {/* Parametre paneli */}
      {showParams && (
        <div className="rounded-xl border border-border bg-card p-4 grid grid-cols-1 md:grid-cols-3 gap-4">
          <div className="space-y-1">
            <div className="flex justify-between text-xs text-muted-foreground">
              <span>Temperature</span>
              <span className="font-mono">{temperature}</span>
            </div>
            <input
              type="range"
              min={0}
              max={2}
              step={0.05}
              value={temperature}
              onChange={(e) => setTemperature(e.target.value)}
              className="w-full accent-primary"
            />
          </div>
          <div className="space-y-1">
            <div className="flex justify-between text-xs text-muted-foreground">
              <span>n_predict</span>
              <span className="font-mono">{nPredict}</span>
            </div>
            <input
              type="range"
              min={16}
              max={4096}
              step={16}
              value={nPredict}
              onChange={(e) => setNPredict(e.target.value)}
              className="w-full accent-primary"
            />
          </div>
          <div className="space-y-1">
            <label className="flex items-center gap-2 text-xs text-muted-foreground cursor-pointer">
              <input
                type="checkbox"
                checked={thinking}
                onChange={(e) => setThinking(e.target.checked)}
                className="accent-primary"
              />
              {t('pg.thinkMode')}
            </label>
            <p className="text-[11px] text-muted-foreground/70">
              {t('pg.thinkHint')}
            </p>
          </div>
          <div className="space-y-1">
            <label className="text-xs text-muted-foreground">{t('pg.system')}</label>
            <input
              value={systemPrompt}
              onChange={(e) => setSystemPrompt(e.target.value)}
              placeholder={t('pg.systemPlaceholder')}
              className="w-full rounded-lg border border-border bg-background px-3 py-1.5 text-sm"
            />
          </div>
        </div>
      )}

      {error && (
        <div className="rounded-lg border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm">
          {error}
        </div>
      )}

      {/* Sohbet */}
      <div
        ref={scrollRef}
        className="flex-1 overflow-y-auto rounded-xl border border-border bg-card/50 p-4 space-y-3 scrollbar-thin"
      >
        {messages.length === 0 && (
          <div className="h-full flex flex-col items-center justify-center text-center gap-2 text-muted-foreground">
            <MessageSquare className="w-10 h-10 opacity-30" />
            <p className="text-sm">
              {targets.length
                ? t('pg.pickAndType')
                : t('pg.startFirst')}
            </p>
          </div>
        )}
        {messages.map((m, i) => (
          <Bubble key={i} role={m.role} content={m.content} reasoning={m.reasoning} stats={m.stats} />
        ))}
        {streaming && (
          <div className="flex items-center gap-2 text-xs text-muted-foreground pl-1">
            <Loader2 className="w-3.5 h-3.5 animate-spin" /> {t('pg.generating')}
          </div>
        )}
      </div>

      {/* Giriş */}
      <div className="flex items-end gap-2">
        <textarea
          value={input}
          onChange={(e) => setInput(e.target.value)}
          onKeyDown={onKeyDown}
          rows={2}
          placeholder={t('pg.inputPlaceholder')}
          className="flex-1 resize-none rounded-xl border border-border bg-card px-4 py-3 text-sm focus:outline-none focus:ring-1 focus:ring-primary"
        />
        <button
          onClick={streaming ? stop : send}
          disabled={!streaming && (!input.trim() || !modelName)}
          className="flex h-[3.25rem] items-center gap-2 rounded-xl bg-primary px-5 text-sm font-medium text-primary-foreground disabled:opacity-40"
        >
          {streaming ? (
            <>
              <Square className="w-4 h-4" /> {t('common.stop')}
            </>
          ) : (
            <>
              <Send className="w-4 h-4" /> {t('pg.send')}
            </>
          )}
        </button>
      </div>
    </div>
  );
}
