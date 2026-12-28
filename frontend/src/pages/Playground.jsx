import { useState, useRef, useEffect } from 'react';
import { useSearchParams } from 'react-router-dom';
import {
  Send,
  Square,
  Trash2,
  MessageSquare,
  Loader2,
  Cpu,
  ThermometerSun,
  ChevronDown,
  Copy,
  Check,
  History,
  Plus,
} from 'lucide-react';
import { chatApi } from '@/lib/api';
import { useT } from '@/lib/i18n';
import { useChatStore } from '@/store/chat';
import { copyText } from '@/lib/clipboard';
import ComparePanel from '@/components/ComparePanel';

function Bubble({ role, content, reasoning, stats, stopped, empty, error }) {
  const { t } = useT();
  const isUser = role === 'user';
  const [showThinking, setShowThinking] = useState(false);
  const [copied, setCopied] = useState(false);
  const notes = [
    error && `⚠️ ${error === true ? t('pg.error') : error}`,
    stopped && t('pg.stoppedByUser'),
    empty && t('pg.emptyReply'),
  ].filter(Boolean);
  const copy = async () => {
    await copyText(content);
    setCopied(true);
    setTimeout(() => setCopied(false), 1500);
  };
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
        {content || (!reasoning && !notes.length ? <span className="opacity-50">…</span> : null)}
        {notes.map((n) => (
          <div key={n} className={content ? 'mt-2' : ''}>{n}</div>
        ))}
        {!isUser && (stats || content) && (
          <div className="mt-1.5 flex items-center gap-2 text-[10px] opacity-60 font-mono">
            {stats}
            {content && (
              <button onClick={copy} title={t(copied ? 'connect.copied' : 'pg.copy')} aria-label={t('pg.copy')} className="hover:text-primary">
                {copied ? <Check className="h-3.5 w-3.5" /> : <Copy className="h-3.5 w-3.5" />}
              </button>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

function Chat() {
  const { t } = useT();
  const [targets, setTargets] = useState(null); // Runner + çiftlik + NPU: şu an sohbet edilebilenler
  const [input, setInput] = useState('');
  const [showParams, setShowParams] = useState(false);
  const [showHistory, setShowHistory] = useState(false);
  const scrollRef = useRef(null);

  const { convs, currentId, streamingId, error, saveFailed, modelName, autoPicked, params } = useChatStore();
  const { setModelName, setError, setParam, open, remove, stop, send: sendMessage } = useChatStore.getState();
  const messages = convs.find((c) => c.id === currentId)?.messages || [];
  const streaming = streamingId !== null;

  useEffect(() => {
    const load = () => chatApi.targets().then((r) => setTargets(r.data)).catch(() => {});
    load();
    const id = setInterval(load, 5000);
    return () => clearInterval(id);
  }, []);

  useEffect(() => {
    if (!targets) return; // ilk liste gelmeden seçim silinmez
    // ilk listede ilk modeli seç; sonra seçili model kaybolursa başka modele geçme, seçimi boşalt
    if (!modelName && !autoPicked && targets.length) {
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

  const send = () => {
    const text = input.trim();
    const target = targets?.find((x) => x.id === modelName);
    if (!text || !target || streaming) return;
    setInput('');
    sendMessage(text, target);
  };

  const onKeyDown = (e) => {
    if (e.key === 'Enter' && !e.shiftKey) {
      e.preventDefault();
      if (streaming) stop();
      else send();
    }
  };

  const del = (c) => {
    if (window.confirm(t('pg.confirmDelete', { title: c.title }))) remove(c.id);
  };

  const toolBtn = (active) =>
    `flex items-center gap-1.5 rounded-lg border px-3 py-2 text-sm disabled:opacity-50 ${
      active ? 'border-primary text-primary' : 'border-border hover:bg-secondary'
    }`;

  return (
    <>
      {/* Üst bar */}
      <div className="flex items-center gap-3 flex-wrap">
        <div className="flex items-center gap-2 ml-auto flex-wrap">
          <div className="relative">
            <select
              value={modelName}
              onChange={(e) => { setModelName(e.target.value); setError(null); }}
              className="appearance-none rounded-lg border border-border bg-card pl-9 pr-8 py-2 text-sm font-mono min-w-[16rem]"
            >
              <option value="">{t('pg.selectRunning')}</option>
              {targets?.map((x) => (
                <option key={x.id} value={x.id}>
                  {x.label} · {t('pg.src.' + x.source)}
                </option>
              ))}
            </select>
            <Cpu className="w-4 h-4 absolute left-3 top-1/2 -translate-y-1/2 text-muted-foreground pointer-events-none" />
            <ChevronDown className="w-4 h-4 absolute right-2.5 top-1/2 -translate-y-1/2 text-muted-foreground pointer-events-none" />
          </div>

          <button onClick={() => setShowParams((v) => !v)} className={toolBtn(showParams)}>
            <ThermometerSun className="w-4 h-4" /> {t('pg.params')}
          </button>

          <button onClick={() => setShowHistory((v) => !v)} className={toolBtn(showHistory)}>
            <History className="w-4 h-4" /> {t('pg.history')}
          </button>

          <button onClick={() => open(null)} disabled={streaming} className={toolBtn(false)}>
            <Plus className="w-4 h-4" /> {t('pg.newChat')}
          </button>
        </div>
      </div>

      {showHistory && (
        <div className="max-h-56 overflow-y-auto rounded-xl border border-border bg-card p-2">
          {convs.length === 0 && <p className="p-2 text-sm text-muted-foreground">{t('pg.noHistory')}</p>}
          {convs.map((c) => (
            <div key={c.id} className={`flex items-center gap-2 rounded-lg px-2 ${c.id === currentId ? 'bg-secondary' : ''}`}>
              <button
                onClick={() => { open(c.id); setShowHistory(false); }}
                disabled={streaming}
                className="min-w-0 flex-1 truncate py-1.5 text-left text-sm hover:text-primary disabled:opacity-50"
              >
                {c.title}
              </button>
              <button
                onClick={() => del(c)}
                disabled={streamingId === c.id}
                title={t('pg.delete')}
                aria-label={t('pg.delete')}
                className="p-1 text-muted-foreground hover:text-destructive disabled:opacity-50"
              >
                <Trash2 className="h-3.5 w-3.5" />
              </button>
            </div>
          ))}
        </div>
      )}

      {/* Parametre paneli */}
      {showParams && (
        <div className="rounded-xl border border-border bg-card p-4 grid grid-cols-1 md:grid-cols-3 gap-4">
          <div className="space-y-1">
            <div className="flex justify-between text-xs text-muted-foreground">
              <span>Temperature</span>
              <span className="font-mono">{params.temperature}</span>
            </div>
            <input
              type="range"
              min={0}
              max={2}
              step={0.05}
              value={params.temperature}
              onChange={(e) => setParam('temperature', e.target.value)}
              className="w-full accent-primary"
            />
          </div>
          <div className="space-y-1">
            <div className="flex justify-between text-xs text-muted-foreground">
              <span>n_predict</span>
              <span className="font-mono">{params.nPredict}</span>
            </div>
            <input
              type="range"
              min={16}
              max={4096}
              step={16}
              value={params.nPredict}
              onChange={(e) => setParam('nPredict', e.target.value)}
              className="w-full accent-primary"
            />
          </div>
          <div className="space-y-1">
            <label className="flex items-center gap-2 text-xs text-muted-foreground cursor-pointer">
              <input
                type="checkbox"
                checked={params.thinking}
                onChange={(e) => setParam('thinking', e.target.checked)}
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
              value={params.systemPrompt}
              onChange={(e) => setParam('systemPrompt', e.target.value)}
              placeholder={t('pg.systemPlaceholder')}
              className="w-full rounded-lg border border-border bg-background px-3 py-1.5 text-sm"
            />
          </div>
        </div>
      )}

      {(error || saveFailed) && (
        <div className="rounded-lg border border-destructive/40 bg-destructive/10 px-3 py-2 text-sm">
          {error ? (error === true ? t('pg.unknownError') : error) : t('pg.saveFailed')}
        </div>
      )}

      {/* Sohbet */}
      <div
        ref={scrollRef}
        className="flex-1 overflow-y-auto rounded-xl border border-border bg-card/50 p-4 space-y-3"
      >
        {messages.length === 0 && (
          <div className="h-full flex flex-col items-center justify-center text-center gap-2 text-muted-foreground">
            <MessageSquare className="w-10 h-10 opacity-30" />
            <p className="text-sm">
              {targets?.length
                ? t('pg.pickAndType')
                : t('pg.startFirst')}
            </p>
          </div>
        )}
        {messages.map((m) => (
          <Bubble key={m.id} {...m} />
        ))}
        {streamingId === currentId && streaming && (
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
    </>
  );
}

export default function Playground() {
  const { t } = useT();
  const [search, setSearch] = useSearchParams();
  const compare = search.get('mode') === 'compare';

  return (
    <div className={`flex flex-col gap-3 ${compare ? '' : 'h-[calc(100vh-var(--chrome,8rem))]'}`}>
      <div className="flex items-center gap-3 flex-wrap">
        <div className="flex items-center gap-2">
          <MessageSquare className="w-5 h-5 text-primary" />
          <h1 className="text-xl font-semibold">Playground</h1>
        </div>
        <div className="flex overflow-hidden rounded-lg border border-border text-sm">
          {[false, true].map((c) => (
            <button
              key={String(c)}
              onClick={() => setSearch(c ? { mode: 'compare' } : {}, { replace: true })}
              aria-pressed={compare === c}
              className={`px-3 py-1.5 ${compare === c ? 'bg-primary text-primary-foreground' : 'text-muted-foreground hover:bg-secondary'}`}
            >
              {t(c ? 'pg.mode.compare' : 'pg.mode.chat')}
            </button>
          ))}
        </div>
      </div>
      {compare ? <ComparePanel /> : <Chat />}
    </div>
  );
}
