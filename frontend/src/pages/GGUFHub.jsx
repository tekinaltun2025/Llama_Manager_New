import { useState, useEffect, useRef } from 'react';
import { Link } from 'react-router-dom';
import {
  Search, Download, RefreshCw, Pause, Play, X, ExternalLink, Loader2,
  GitBranch, Scale, Database, FileText, Globe, Package, Cpu, Unlock, Minimize2, Brain, Code, Wrench,
  Image, AudioLines, Network, MessageSquare, Plug, Languages, Hash,
} from 'lucide-react';
import { ggufApi } from '@/lib/api';
import { useT } from '@/lib/i18n';
import { tagKind } from '@/lib/tagKind';

const ST = {
  queued: 'gh.st.queued',
  downloading: 'gh.st.downloading',
  paused: 'gh.st.paused',
  completed: 'gh.st.completed',
  failed: 'gh.st.failed',
  cancelled: 'gh.st.cancelled',
};

const hfPath = (name) => name.split('/').map(encodeURIComponent).join('/');

// Yayıncı logosu; adres yoksa ya da açılmazsa baş harf
function Avatar({ url, owner }) {
  const [failed, setFailed] = useState(false);
  const box = 'w-[54px] h-[54px] shrink-0 rounded-md';
  return url && !failed ? (
    <img src={url} alt="" width={54} height={54} loading="lazy" referrerPolicy="no-referrer"
      onError={() => setFailed(true)} className={`${box} object-cover`} />
  ) : (
    <span aria-hidden="true" className={`${box} flex items-center justify-center bg-secondary border text-xl font-bold text-muted-foreground`}>
      {owner[0]?.toUpperCase()}
    </span>
  );
}

const TAG_ICON = {
  base: GitBranch, license: Scale, dataset: Database, paper: FileText, region: Globe, format: Package,
  engine: Cpu, uncensored: Unlock, quant: Minimize2, reasoning: Brain, code: Code, tools: Wrench,
  vision: Image, audio: AudioLines, embedding: Network, chat: MessageSquare, compat: Plug,
  language: Languages, other: Hash,
};

// Etiket: '#' yerine türünü gösteren ikon, üstüne gelince türün adı
function TagChip({ tag }) {
  const { t } = useT();
  const kind = tagKind(tag);
  const Icon = TAG_ICON[kind];
  return (
    <span title={t(`gh.tag.${kind}`)} className="max-w-full inline-flex items-center gap-1 text-xs px-1.5 py-0.5 border rounded text-muted-foreground">
      <Icon aria-hidden="true" className="h-3 w-3 shrink-0" />
      <span className="truncate">{tag}</span>
    </span>
  );
}

const STATUS_COLOR = {
  downloading: 'text-primary',
  paused: 'text-warning',
  completed: 'text-success',
  failed: 'text-danger',
};

// Dosya adından nicemleme etiketi (Q4_K_M, UD-Q4_K_XL, IQ4_XXS, BF16 ...)
const QUANT = /(?:^|[-._])((?:UD-)?(?:[IT]?Q\d(?:_\d+)?(?:_(?:K|XXS|XS|S|M|L|XL|NL))*|BF16|FP?16|F32))(?=[-._]|$)/i;
// Önce dosya adı, yoksa klasör adı
const quantOf = (name) =>
  name.replace(/\.gguf$/i, '').split('/').reverse().map((s) => s.match(QUANT)?.[1]).find(Boolean)?.toUpperCase();

const PAGE = 20;
const CAP = 100; // sunucudaki SEARCH_CAP ile aynı

const isActive = (d) => d.status === 'queued' || d.status === 'downloading';

// Tüm depo indirmesinde dosya adı yerine depo adı görünür
const rowName = (d) => (d.filename === 'config.json' ? d.model_id : d.filename);

function DownloadRow({ download: d, onPause, onResume, onCancel, onDismiss }) {
  const { t } = useT();
  const unknown = d.status === 'downloading' && !d.total_bytes; // boyut henüz okunmadı
  const finished = ['completed', 'failed', 'cancelled'].includes(d.status);
  const btn = 'p-1 border rounded-md text-muted-foreground hover:bg-secondary shrink-0';
  const action = (Icon, label, onClick) => (
    <button onClick={() => onClick(d)} className={btn} title={label} aria-label={label}>
      <Icon className="h-3 w-3" />
    </button>
  );

  return (
    <div className="space-y-1">
      <div className="flex items-start gap-2 text-xs">
        <span className="flex-1 min-w-0 font-medium break-all">{rowName(d)}</span>
        {d.status === 'downloading' && action(Pause, t('gh.pause'), onPause)}
        {(d.status === 'paused' || d.status === 'failed') && action(Play, t('gh.resume'), onResume)}
        {finished ? action(X, t('gh.dismiss'), onDismiss) : action(X, t('common.cancel'), onCancel)}
      </div>
      <div className="flex flex-wrap items-center gap-x-2 text-xs text-muted-foreground">
        <span className="break-all">{d.model_id}</span>
        <span className={STATUS_COLOR[d.status] || ''}>{d.status in ST ? t(ST[d.status]) : d.status}</span>
        {!unknown && <span>{d.percent.toFixed(1)}%</span>}
        {d.status === 'downloading' && d.speed_mbps > 0 && <span>{d.speed_mbps.toFixed(1)} MB/s</span>}
        {d.status === 'downloading' && d.eta_seconds != null && <span>{Math.round(d.eta_seconds)}s</span>}
        {d.status === 'completed' && <Link to="/farm" className="text-primary">{t('gh.openFarm')}</Link>}
      </div>
      <div className="w-full bg-secondary rounded-full h-1">
        <div
          className={`bg-primary h-1 rounded-full transition-all duration-300 ${unknown ? 'animate-pulse opacity-50' : ''}`}
          style={{ width: unknown ? '100%' : `${d.percent}%` }}
        ></div>
      </div>
      {d.status === 'failed' && <div className="text-xs text-danger break-words">{d.error_message}</div>}
    </div>
  );
}

export default function GGUFHub() {
  const { t, lang } = useT();
  const locale = lang === 'tr' ? 'tr-TR' : 'en-US';
  const [searchQuery, setSearchQuery] = useState('');
  const [searchResults, setSearchResults] = useState([]);
  const [loading, setLoading] = useState(false);
  const [searchError, setSearchError] = useState(null);
  const [hasMore, setHasMore] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [moreError, setMoreError] = useState(null);
  const [capped, setCapped] = useState(false); // liste bitmedi, sınır bitirdi
  const [sort, setSort] = useState('downloads');
  const [fits, setFits] = useState(false);
  const [format, setFormat] = useState('gguf');
  const [formats, setFormats] = useState([{ id: 'gguf', name: 'GGUF', status: 'ready' }]);
  const [downloads, setDownloads] = useState([]);
  const [downloadError, setDownloadError] = useState(null);
  const [selectedRepo, setSelectedRepo] = useState(null);
  const [repo, setRepo] = useState({}); // { id, files } | { id, error }
  const [downloading, setDownloading] = useState(false);

  const searchNo = useRef(0); // geç gelen eski yanıtlar yok sayılır
  const lastSearch = useRef({}); // devam sayfaları kutudaki yazıyla değil, aranan sorguyla istenir
  const nextOffset = useRef(0); // sunucunun verdiği, sonraki sayfanın başlayacağı sıra
  const sentinel = useRef(null);

  useEffect(() => {
    loadDownloads();
  }, []);

  useEffect(() => {
    handleSearch();
  }, [sort, fits, format]);

  // Sebep yazıları sunucudan dile göre gelir
  useEffect(() => {
    ggufApi
      .formats()
      .then((res) => setFormats(res.data))
      .catch((e) => console.error('Failed to load formats:', e));
  }, [lang]);

  // Süren indirme varken listeyi tazele
  const polling = downloads.some(isActive);
  useEffect(() => {
    if (!polling) return;
    const id = setInterval(loadDownloads, 2000);
    return () => clearInterval(id);
  }, [polling]);

  useEffect(() => {
    if (!selectedRepo) return;
    let stale = false;
    setRepo({});
    ggufApi
      .hfRepoFiles(selectedRepo, format)
      .then((res) => !stale && setRepo({ id: selectedRepo, files: res.data }))
      .catch((e) => !stale && setRepo({ id: selectedRepo, error: e.response?.data?.detail || t('gh.errFiles') }));
    const onKey = (e) => e.key === 'Escape' && setSelectedRepo(null);
    window.addEventListener('keydown', onKey);
    return () => {
      stale = true;
      window.removeEventListener('keydown', onKey);
    };
  }, [selectedRepo]);

  const loadDownloads = async () => {
    try {
      const res = await ggufApi.listDownloads();
      setDownloads(res.data);
    } catch (e) {
      console.error('Failed to load downloads:', e);
    }
  };

  const applyCursor = ({ has_more, next_offset }) => {
    nextOffset.current = next_offset;
    setHasMore(has_more);
    setCapped(!has_more && next_offset >= CAP);
  };

  const handleSearch = async () => {
    const no = ++searchNo.current;
    setLoading(true);
    setSearchError(null);
    setHasMore(false);
    setLoadingMore(false);
    setMoreError(null);
    setCapped(false);
    lastSearch.current = { query: searchQuery.trim(), sort, fits, format };
    try {
      const res = await ggufApi.hfSearch(searchQuery.trim(), null, PAGE, sort, fits, 0, format);
      if (no !== searchNo.current) return;
      setSearchResults(res.data.models);
      applyCursor(res.data);
    } catch (e) {
      if (no !== searchNo.current) return;
      console.error('HF search failed:', e);
      setSearchResults([]);
      setSearchError(e.response?.data?.detail || t('gh.errSearch'));
    } finally {
      if (no === searchNo.current) setLoading(false);
    }
  };

  const loadMore = async () => {
    const no = searchNo.current;
    const { query, sort, fits, format } = lastSearch.current;
    setLoadingMore(true);
    setMoreError(null);
    try {
      const res = await ggufApi.hfSearch(query, null, PAGE, sort, fits, nextOffset.current, format);
      if (no !== searchNo.current) return;
      const { models } = res.data;
      // liste istekler arasında kayabilir: aynı model iki kez eklenmez
      setSearchResults((old) => {
        const seen = new Set(old.map((m) => m.model_id));
        return [...old, ...models.filter((m) => !seen.has(m.model_id))];
      });
      applyCursor(res.data);
    } catch (e) {
      if (no !== searchNo.current) return;
      console.error('HF search failed:', e);
      setMoreError(e.response?.data?.detail || t('gh.errMore'));
    }
    setLoadingMore(false);
  };

  // Liste sonu görünürken sonraki sayfa istenir. Her eklemeden sonra yeniden gözlenir: uzun ekranda
  // liste sonu hâlâ görünürse devamı da gelsin. Hata varken yalnızca "Yeniden dene" ister.
  useEffect(() => {
    const el = sentinel.current;
    if (!el || !hasMore || loading || loadingMore || moreError) return undefined;
    const io = new IntersectionObserver((entries) => {
      if (!entries.some((e) => e.isIntersecting)) return;
      io.disconnect();
      loadMore();
    });
    io.observe(el);
    return () => io.disconnect();
  }, [searchResults.length, hasMore, loading, loadingMore, moreError]);

  // İndir / duraklat / devam / iptal: ortak hata gösterimi ve tazeleme
  const act = async (request) => {
    setDownloading(true);
    setDownloadError(null);
    try {
      await request();
    } catch (e) {
      console.error('Download action failed:', e);
      setDownloadError(e.response?.data?.detail || t('gh.errDownload'));
    }
    await loadDownloads();
    setDownloading(false);
  };

  const start = (modelId, filename) => act(() => ggufApi.startDownload(modelId, filename));

  const rows = [...downloads].sort((a, b) => isActive(b) - isActive(a));

  const fileUrl = (filename) => `https://huggingface.co/${selectedRepo}/resolve/main/${hfPath(filename)}`;

  const fileMeta = (name, size, fitsMemory) => (
    <div className="flex flex-wrap items-center gap-2 text-xs text-muted-foreground">
      {quantOf(name) && <span className="px-1.5 border rounded text-foreground">{quantOf(name)}</span>}
      {size != null && <span>{(size / 1e9).toFixed(1)} GB</span>}
      {fitsMemory === false && <span className="text-danger font-medium">{t('gh.noMemory')}</span>}
    </div>
  );

  const downloadButton = (filename, label) => {
    const row = rows.find((d) => d.model_id === selectedRepo && d.filename === filename);
    const busy = row && isActive(row);
    return (
      <button
        onClick={() => start(selectedRepo, filename)}
        disabled={downloading || busy}
        className="flex items-center gap-1 shrink-0 px-3 py-1 border rounded-md text-xs text-primary hover:bg-primary/10 disabled:opacity-50"
      >
        <Download className="h-3 w-3" /> {busy ? t(ST[row.status]) : label}
      </button>
    );
  };

  const files = repo.id === selectedRepo ? repo.files : null;
  const isGguf = format === 'gguf';
  const current = formats.find((f) => f.id === format);
  const ready = current?.status === 'ready'; // bu panel açabiliyor: kart tıklanır
  const Title = ready ? 'button' : 'span';

  return (
    <div className="flex flex-col gap-4 min-h-[calc(100vh-var(--chrome,9.5rem))]">
      <div className="flex flex-wrap items-center gap-2">
        <div className="flex gap-2 flex-1 min-w-[min(24rem,100%)]">
          <input
            type="text"
            placeholder={isGguf ? t('gh.searchPlaceholder') : t('gh.searchPlaceholderOther')}
            value={searchQuery}
            onChange={(e) => setSearchQuery(e.target.value)}
            onKeyDown={(e) => e.key === 'Enter' && handleSearch()}
            className="flex-1 min-w-0 px-3 py-1.5 border rounded-md text-sm bg-field text-field-foreground placeholder:text-field-placeholder focus:outline-none focus:ring-2 focus:ring-primary"
          />
          <button
            onClick={handleSearch}
            disabled={loading}
            className="flex items-center gap-2 px-4 py-1.5 border rounded-md text-sm bg-primary text-primary-foreground disabled:opacity-50"
          >
            {loading ? <Loader2 className="h-4 w-4 animate-spin" /> : <Search className="h-4 w-4" />} {t('gh.search')}
          </button>
        </div>
        <div className="flex flex-wrap gap-1" role="group" aria-label={t('gh.sortBy')}>
          {['downloads', 'likes', 'createdAt'].map((s) => (
            <button
              key={s}
              onClick={() => setSort(s)}
              disabled={loading}
              aria-pressed={sort === s}
              className={`px-3 py-1 border rounded-pill text-xs disabled:opacity-50 ${
                sort === s ? 'bg-primary text-primary-foreground' : 'text-muted-foreground hover:bg-secondary'
              }`}
            >
              {t(`gh.sort.${s}`)}
            </button>
          ))}
        </div>
        <select
          value={format}
          disabled={loading}
          onChange={(e) => {
            setFormat(e.target.value);
            setSelectedRepo(null); // açık yan panel eski türün dosyalarını gösterir
          }}
          aria-label={t('gh.format')}
          title={t('gh.format')}
          className="px-2 py-1 border rounded-md text-xs bg-field text-field-foreground disabled:opacity-50"
        >
          {formats.map((f) => (
            <option key={f.id} value={f.id}>{f.name}</option>
          ))}
        </select>
        <label className="flex items-center gap-2 text-sm" title={t('gh.fitsHint')}>
          <input type="checkbox" checked={fits && isGguf} disabled={loading || !isGguf} onChange={(e) => setFits(e.target.checked)} />
          {t('gh.fits')}
        </label>
        <button
          onClick={loadDownloads}
          className="p-2 border rounded-md hover:bg-secondary"
          title={t('common.refresh')}
          aria-label={t('common.refresh')}
        >
          <RefreshCw className="h-4 w-4" />
        </button>
      </div>

      {!ready && current?.reason && <p className="text-sm text-warning">{current.reason}</p>}

      {loading ? (
        <p className="text-muted-foreground">{t('gh.searching')}</p>
      ) : searchError ? (
        <p className="text-danger">{searchError}</p>
      ) : searchResults.length === 0 && !hasMore ? (
        <p className="text-muted-foreground">{t('gh.noResults')}</p>
      ) : (
        <>
        <div className="grid grid-cols-1 sm:grid-cols-2 xl:grid-cols-3 gap-3">
          {searchResults.map((m) => (
            <div
              key={m.model_id}
              onClick={ready ? () => setSelectedRepo(m.model_id) : undefined}
              className={`min-w-0 border p-3 rounded-lg bg-secondary/40 space-y-1.5 ${
                ready ? 'cursor-pointer hover:border-primary transition-colors' : ''
              }`}
            >
              <div className="flex items-start gap-2">
                <Avatar url={m.avatar_url} owner={m.author || m.model_id} />
                {/* motoru olmayan türde dosya listesi açılmaz: başlık düğme değil */}
                <Title className="flex-1 min-w-0 text-left text-sm font-bold break-words [overflow-wrap:anywhere]">
                  {m.model_id}
                </Title>
                <a
                  href={m.url}
                  target="_blank"
                  rel="noreferrer"
                  onClick={(e) => e.stopPropagation()}
                  title={t('gh.hfPage')}
                  className="text-primary mt-1"
                >
                  <ExternalLink className="h-3 w-3" />
                </a>
              </div>
              <div className="text-xs text-muted-foreground">
                {[
                  t('gh.downloadsCount', { n: (m.downloads ?? 0).toLocaleString(locale) }),
                  t('gh.likes', { n: (m.likes ?? 0).toLocaleString(locale) }),
                  m.created_at && new Date(m.created_at).toLocaleDateString(locale),
                ].filter(Boolean).join(' · ')}
              </div>
              <div className="text-xs text-muted-foreground">
                {[
                  isGguf && t('gh.ggufFiles', { n: m.gguf_files.length }),
                  m.min_gb != null && (m.min_gb === m.max_gb ? `${m.min_gb} GB` : `${m.min_gb}–${m.max_gb} GB`),
                ].filter(Boolean).join(' · ')}
              </div>
              <div className="flex flex-wrap gap-1">
                {!isGguf && (
                  <>
                    <span className="text-xs px-1.5 py-0.5 border rounded">{current?.name}</span>
                    {!ready && (
                      <span title={current?.reason} className="text-xs px-1.5 py-0.5 border rounded text-danger">
                        {t('gh.unsupported')}
                      </span>
                    )}
                  </>
                )}
                {m.tags?.slice(0, 3).map((tag) => <TagChip key={tag} tag={tag} />)}
              </div>
            </div>
          ))}
        </div>
        {/* Yeri baştan ayrılır: liste sonuna gelindiğinde "yükleniyor" satırı görünür alanda olur */}
        {(hasMore || loadingMore || moreError) && (
          <div ref={sentinel} className="min-h-[2rem] flex flex-wrap items-center justify-center gap-2 text-xs">
            {loadingMore && (
              <span className="flex items-center gap-2 text-muted-foreground">
                <Loader2 className="h-3 w-3 animate-spin" /> {t('gh.loadingMore')}
              </span>
            )}
            {moreError && (
              <>
                <span className="text-danger">{moreError}</span>
                <button onClick={loadMore} className="px-3 py-1 border rounded-md text-primary hover:bg-primary/10">
                  {t('gh.retry')}
                </button>
              </>
            )}
          </div>
        )}
        </>
      )}
      {capped && <p className="text-center text-xs text-muted-foreground">{t('gh.capHint')}</p>}

      {(rows.length > 0 || downloadError) && (
        <div className="sticky bottom-0 mt-auto z-10 max-h-44 overflow-y-auto border rounded-lg bg-card shadow-lg p-3 space-y-2">
          {downloadError && <p className="text-xs text-danger">{downloadError}</p>}
          {rows.map((d) => (
            <DownloadRow
              key={d.download_id}
              download={d}
              onPause={() => act(() => ggufApi.pauseDownload(d.download_id))}
              onResume={() => start(d.model_id, d.filename)}
              onCancel={() =>
                window.confirm(t('gh.confirmCancel', { name: rowName(d) })) && act(() => ggufApi.cancelDownload(d.download_id))
              }
              onDismiss={() =>
                // başarısız indirmeyi kaldırmak yarım dosyayı da siler
                (d.status !== 'failed' || window.confirm(t('gh.confirmDismiss', { name: rowName(d) }))) &&
                act(() => ggufApi.dismissDownload(d.download_id))
              }
            />
          ))}
        </div>
      )}

      {selectedRepo && (
        <div className="fixed inset-0 z-50 flex justify-end">
          <div className="absolute inset-0 bg-black/60" onClick={() => setSelectedRepo(null)} />
          <aside
            role="dialog"
            aria-label={selectedRepo}
            className="relative flex flex-col w-full sm:w-[28rem] h-full bg-card border-l"
          >
            <div className="flex items-start gap-2 p-4 border-b">
              <h3 className="flex-1 min-w-0 font-semibold [overflow-wrap:anywhere]">{selectedRepo}</h3>
              <button
                onClick={() => setSelectedRepo(null)}
                className="p-1 border rounded-md hover:bg-secondary"
                title={t('gh.close')}
                aria-label={t('gh.close')}
              >
                <X className="h-4 w-4" />
              </button>
            </div>
            <div className="flex-1 overflow-y-auto p-4 space-y-4">
              {downloadError && <p className="text-xs text-danger">{downloadError}</p>}
              {repo.id === selectedRepo && repo.error ? (
                <p className="text-danger">{repo.error}</p>
              ) : !files ? (
                <p className="text-muted-foreground">{t('common.loading')}</p>
              ) : !isGguf ? (
                files.repo && (
                  <div className="space-y-2 p-2 bg-secondary/40 rounded">
                    <div className="text-xs text-muted-foreground">
                      {(files.repo.size / 1e9).toFixed(1)} GB · {t('gh.repoFiles', { n: files.repo.files })}
                    </div>
                    {!files.repo.fits && <p className="text-xs text-danger font-medium">{t('gh.noMemory')}</p>}
                    {files.repo.reason
                      ? <p className="text-xs text-warning">{files.repo.reason}</p>
                      : downloadButton('config.json', t('gh.download'))}
                  </div>
                )
              ) : (
                <>
                  <h4 className="text-sm font-medium">{t('gh.standalone')}</h4>
                  <div className="space-y-2">
                    {files.standalone.length === 0 ? (
                      <p className="text-xs text-muted-foreground">{t('gh.noStandalone')}</p>
                    ) : (
                      files.standalone.map((f) => (
                        <div key={f.filename} className="flex items-center gap-2 p-2 bg-secondary/40 rounded">
                          <div className="flex-1 min-w-0 space-y-1">
                            <div className="text-sm [overflow-wrap:anywhere]">{f.filename}</div>
                            {fileMeta(f.filename, f.size, f.fits)}
                          </div>
                          <a
                            href={fileUrl(f.filename)}
                            target="_blank"
                            rel="noreferrer"
                            title={t('gh.directLink')}
                            className="text-primary"
                          >
                            <ExternalLink className="h-3 w-3" />
                          </a>
                          {downloadButton(f.filename, t('gh.download'))}
                        </div>
                      ))
                    )}
                  </div>

                  {files.split_groups.length > 0 && (
                    <>
                      <h4 className="text-sm font-medium">{t('gh.sharded')}</h4>
                      <div className="space-y-2">
                        {files.split_groups.map((g) => (
                          <div key={g.base} className="p-2 rounded-md bg-secondary/40 space-y-2">
                            <div className="font-bold text-sm [overflow-wrap:anywhere]">{g.base}</div>
                            <div className="text-xs text-muted-foreground">{t('gh.parts', { n: g.parts.length })}</div>
                            {fileMeta(g.base, g.size, g.fits)}
                            <div className="space-y-1">
                              {g.parts.map((p) => (
                                <a
                                  key={p.filename}
                                  href={fileUrl(p.filename)}
                                  target="_blank"
                                  rel="noreferrer"
                                  title={t('gh.directLink')}
                                  className="flex items-center gap-1 text-xs text-primary [overflow-wrap:anywhere]"
                                >
                                  <ExternalLink className="h-3 w-3 shrink-0" /> <span className="min-w-0">{p.filename}</span>
                                </a>
                              ))}
                            </div>
                            {downloadButton(g.parts[0].filename, t('gh.download'))}
                          </div>
                        ))}
                      </div>
                    </>
                  )}
                </>
              )}
            </div>
          </aside>
        </div>
      )}
    </div>
  );
}
