// Sohbet durumu bileşen dışında: sayfa değişince akış sürer, geçmiş localStorage'da kalır
import { create } from 'zustand';
import { getLang } from '@/lib/i18n';
import { errorText } from '@/lib/errors';

const KEY = 'lm_chats';
const MAX_CONVS = 50;
const uid = () => Date.now().toString(36) + Math.random().toString(36).slice(2, 7);

function read() {
  try {
    const d = JSON.parse(localStorage.getItem(KEY));
    // bozuk kayıt uygulamayı düşürmesin: yalnızca düzgün girdiler alınır
    return {
      convs: d.convs
        .filter((c) => c?.id && Array.isArray(c.messages))
        .map((c) => ({ ...c, messages: c.messages.filter((m) => m?.role) })),
      currentId: d.currentId,
      deleted: Array.isArray(d.deleted) ? d.deleted : [],
    };
  } catch {
    return { convs: [], currentId: null, deleted: [] };
  }
}

// Başka sekmenin yazdıkları korunur: sohbet başına yeni olan kazanır, silinenler (deleted) geri gelmez
function merge(mine, other, streamingId) {
  const deleted = [...new Set([...other.deleted, ...mine.deleted])].slice(-200);
  const byId = new Map(other.convs.map((c) => [c.id, c]));
  for (const c of mine.convs) {
    const o = byId.get(c.id);
    if (!o || c.id === streamingId || (c.updated || 0) >= (o.updated || 0)) byId.set(c.id, c);
  }
  deleted.forEach((id) => byId.delete(id));
  const convs = [...byId.values()].sort((a, b) => (b.updated || 0) - (a.updated || 0)).slice(0, MAX_CONVS);
  return { convs, deleted };
}

function load() {
  const d = read();
  // yarıda kalan (sayfa kapanmış) boş yanıt "…" olarak asılı kalmasın
  const convs = d.convs.map((c) => ({
    ...c,
    messages: c.messages.map((m) =>
      m.role === 'assistant' && !m.content && !m.reasoning && !m.error && !m.empty ? { ...m, stopped: true } : m
    ),
  }));
  return { ...d, convs };
}

// Modele giden geçmiş: boş ya da hatalı yanıt, sorusuyla birlikte dışarıda kalır (roller sırayla gitsin)
function payloadMessages(messages) {
  const out = [];
  for (const m of messages) {
    if (m.role === 'assistant' && (!m.content || m.error)) {
      if (out[out.length - 1]?.role === 'user') out.pop();
    } else out.push({ role: m.role, content: m.content });
  }
  return out;
}

export const useChatStore = create((set, get) => {
  let controller = null;

  const sync = () => {
    const next = merge(get(), read(), get().streamingId);
    const { currentId, streamingId } = get();
    if (next.deleted.includes(streamingId)) controller?.abort();
    set({ ...next, currentId: next.deleted.includes(currentId) ? null : currentId });
  };
  window.addEventListener('storage', (e) => e.key === KEY && sync());

  const save = () => {
    sync();
    const { convs, currentId, deleted } = get();
    try {
      localStorage.setItem(KEY, JSON.stringify({ convs, currentId, deleted }));
      set({ saveFailed: false });
    } catch {
      set({ saveFailed: true });
    }
  };

  // Sohbet bu arada silindiyse güncelleme yok sayılır
  const patch = (convId, msgId, data) =>
    set((s) => ({
      convs: s.convs.map((c) =>
        c.id !== convId ? c : { ...c, messages: c.messages.map((m) => (m.id === msgId ? { ...m, ...data } : m)) }
      ),
    }));

  return {
    ...load(),
    saveFailed: false,
    streamingId: null, // akışın yazdığı sohbet
    error: null,
    modelName: '', // seçili hedefin id'si: "kaynak:model"
    autoPicked: false,
    params: { temperature: 0.8, nPredict: 1024, systemPrompt: '', thinking: true },

    setModelName: (modelName) => set({ modelName, autoPicked: true }),
    setError: (error) => set({ error }),
    setParam: (key, value) => set((s) => ({ params: { ...s.params, [key]: value } })),

    open: (id) => {
      set({ currentId: id, error: null });
      save();
    },

    remove: (id) => {
      if (get().streamingId === id) get().stop();
      set((s) => ({
        convs: s.convs.filter((c) => c.id !== id),
        deleted: [...s.deleted, id],
        currentId: s.currentId === id ? null : s.currentId,
      }));
      save();
    },

    stop: () => controller?.abort(),

    send: async (text, target) => {
      const { streamingId, convs, currentId, params } = get();
      if (streamingId) return;

      const old = convs.find((c) => c.id === currentId);
      const convId = old?.id || uid();
      const reply = { id: uid(), role: 'assistant', content: '' };
      const history = [...(old?.messages || []), { id: uid(), role: 'user', content: text }];
      const conv = { id: convId, title: old?.title || text.slice(0, 60), messages: [...history, reply], updated: Date.now() };
      set({
        convs: [conv, ...convs.filter((c) => c.id !== convId)].slice(0, MAX_CONVS),
        currentId: convId,
        streamingId: convId,
        error: null,
      });
      save();

      const own = new AbortController();
      controller = own;

      const msgs = payloadMessages(history);
      if (params.systemPrompt.trim()) msgs.unshift({ role: 'system', content: params.systemPrompt.trim() });

      const t0 = performance.now();
      let tokens = 0;
      let acc = '';
      let thought = '';

      try {
        const res = await fetch('/api/chat/', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json', 'X-Lang': getLang() },
          body: JSON.stringify({
            model_name: target.model,
            source: target.source,
            messages: msgs,
            stream: true,
            temperature: parseFloat(params.temperature),
            n_predict: parseInt(params.nPredict),
            think: params.thinking,
          }),
          signal: own.signal,
        });

        if (!res.ok) {
          if (res.status === 401) window.dispatchEvent(new Event('lm:unauthorized'));
          const detail = await res.text();
          let msg = detail;
          try { msg = JSON.parse(detail).detail || detail; } catch { /* düz metin */ }
          throw new Error(errorText(msg || `HTTP ${res.status}`));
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
            let obj;
            try {
              obj = JSON.parse(payload);
            } catch {
              continue; // parça henüz tam JSON değil
            }
            // Sunucu hatayı akışın içinde gönderir: {"error": "..."}
            if (obj.error) throw new Error(errorText(obj.error));
            // OpenAI uyumlu akış: choices[0].delta.{content,reasoning_content}
            const delta = obj.choices?.[0]?.delta || {};
            if (!delta.content && !delta.reasoning_content) continue;
            acc += delta.content || '';
            thought += delta.reasoning_content || '';
            tokens += (delta.content ? 1 : 0) + (delta.reasoning_content ? 1 : 0);
            patch(convId, reply.id, { content: acc, reasoning: thought });
          }
        }

        const secs = (performance.now() - t0) / 1000;
        const tps = secs > 0 ? (tokens / secs).toFixed(1) : '—';
        patch(convId, reply.id, {
          empty: !acc && !thought,
          stats: `${tokens} token · ${tps} t/s · ${secs.toFixed(1)}s`,
        });
      } catch (e) {
        if (e.name === 'AbortError') {
          patch(convId, reply.id, { stopped: true });
        } else {
          set({ error: e.message || true });
          patch(convId, reply.id, { error: e.message || true });
        }
      } finally {
        if (controller === own) {
          controller = null;
          // bitmiş yanıt, diğer sekmelerdeki yarım kopyadan yeni sayılsın
          set((s) => ({
            convs: s.convs.map((c) => (c.id === convId ? { ...c, updated: Date.now() } : c)),
            streamingId: null,
          }));
        }
        save();
      }
    },
  };
});
