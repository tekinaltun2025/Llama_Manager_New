import { useState, useEffect } from 'react';
import {
  Search,
  Download,
  RefreshCw,
  Package,
  Pause,
  X,
  Trash2,
  Folder,
  Database,
  CheckCircle2,
  AlertCircle,
  Loader2,
  ExternalLink,
} from 'lucide-react';
import { ggufApi } from '@/lib/api';
import { formatBytes } from '@/lib/utils';
import { useT } from '@/lib/i18n';

const ST = {
  queued: 'gh.st.queued',
  downloading: 'gh.st.downloading',
  paused: 'gh.st.paused',
  completed: 'gh.st.completed',
  failed: 'gh.st.failed',
  cancelled: 'gh.st.cancelled',
};

const hfPath = (name) => name.split('/').map(encodeURIComponent).join('/');

function DownloadProgressBar({ download }) {
  const { t } = useT();
  const [paused, setPaused] = useState(download.status === 'paused');

  const handlePauseResume = async () => {
    if (paused) {
      // Resume not implemented via separate endpoint; re-start download
      await ggufApi.startDownload(download.model_id, download.filename);
      setPaused(false);
    } else {
      await ggufApi.pauseDownload(download.download_id);
      setPaused(true);
    }
  };

  const handleCancel = async () => {
    await ggufApi.cancelDownload(download.download_id);
  };

  const statusColor = {
    queued: 'text-muted-foreground',
    downloading: 'text-primary',
    paused: 'text-warning',
    completed: 'text-success',
    failed: 'text-destructive',
    cancelled: 'text-muted-foreground',
  }[download.status] || 'text-muted-foreground';

  return (
    <div className="border p-4 rounded-lg bg-card space-y-3">
      <div className="flex items-center justify-between">
        <div>
          <div className="font-medium">{download.filename}</div>
          <div className="text-xs text-muted-foreground">{download.model_id}</div>
        </div>
        <span className={`text-xs font-medium px-2 py-1 rounded-full border ${statusColor}`}>
          {download.status in ST ? t(ST[download.status]) : download.status}
        </span>
      </div>

      <div className="w-full bg-secondary rounded-full h-2">
        <div
          className={`bg-primary h-2 rounded-full transition-all duration-300`}
          style={{ width: `${download.percent}%` }}
        ></div>
      </div>

      <div className="flex justify-between text-xs text-muted-foreground">
        <span>{download.percent.toFixed(1)}%</span>
        <span>
          {download.speed_mbps.toFixed(1)} MB/s
        </span>
        <span>
          {download.eta_seconds ? Math.round(download.eta_seconds) + 's' : '--'}
        </span>
      </div>

      <div className="flex gap-2">
        {download.status === 'downloading' ? (
          <button
            onClick={handlePauseResume}
            className="flex items-center gap-1 px-3 py-1.5 border rounded-md text-sm text-muted-foreground hover:bg-secondary"
          >
            <Pause className="h-3 w-3" /> {paused ? t('gh.resume') : t('gh.pause')}
          </button>
        ) : null}
        {download.status === 'failed' ? (
          <span className="text-xs text-destructive">{download.error_message}</span>
        ) : null}
        <button
          onClick={handleCancel}
          className="px-3 py-1.5 border rounded-md text-sm text-muted-foreground hover:bg-secondary"
        >
          <X className="h-3 w-3 mr-1" /> {t('common.cancel')}
        </button>
      </div>
    </div>
  );
}

export default function GGUFHub() {
  const { t, lang } = useT();
  const [searchQuery, setSearchQuery] = useState('');
  const [searchResults, setSearchResults] = useState([]);
  const [loading, setLoading] = useState(false);
  const [searchError, setSearchError] = useState(null);
  const [searchedQuery, setSearchedQuery] = useState('');
  const [sort, setSort] = useState('downloads');
  const [fits, setFits] = useState(false);
  const [localModels, setLocalModels] = useState([]);
  const [downloads, setDownloads] = useState([]);
  const [selectedRepo, setSelectedRepo] = useState(null);
  const [repoFiles, setRepoFiles] = useState(null);
  const [downloading, setDownloading] = useState(false);

  useEffect(() => {
    loadLocalModels();
    loadDownloads();
  }, []);

  useEffect(() => {
    handleSearch();
  }, [sort, fits]);

  const loadLocalModels = async () => {
    try {
      const res = await ggufApi.listWithMeta();
      setLocalModels(res.data);
    } catch (e) {
      console.error('Failed to load local models:', e);
    }
  };

  const loadDownloads = async () => {
    try {
      const res = await ggufApi.listDownloads();
      setDownloads(res.data);
    } catch (e) {
      console.error('Failed to load downloads:', e);
    }
  };

  const handleSearch = async () => {
    setLoading(true);
    setSearchError(null);
    try {
      const res = await ggufApi.hfSearch(searchQuery.trim(), null, 20, sort, fits);
      setSearchResults(res.data.models);
      setSearchedQuery(searchQuery.trim());
    } catch (e) {
      console.error('HF search failed:', e);
      setSearchResults([]);
      setSearchError(e.response?.data?.detail || t('gh.errSearch'));
    } finally {
      setLoading(false);
    }
  };

  const handleRepoSelect = async (modelId) => {
    setSelectedRepo(modelId);
    try {
      const res = await ggufApi.hfRepoFiles(modelId);
      setRepoFiles(res.data);
    } catch (e) {
      console.error('Failed to load repo files:', e);
    }
  };

  const handleDownload = async (modelId, filename) => {
    setDownloading(true);
    try {
      const res = await ggufApi.startDownload(modelId, filename);
      setDownloading(false);
      await loadDownloads();
    } catch (e) {
      console.error('Download failed:', e);
      setDownloading(false);
    }
  };

  return (
    <div className="space-y-6">
      <div className="flex flex-col lg:flex-row lg:items-center justify-between gap-4">
        <div>
          <h2 className="text-3xl font-bold">GGUF Hub</h2>
          <p className="text-muted-foreground">
            {t('gh.intro')}
          </p>
        </div>
        <div className="flex gap-2">
          <button
            onClick={loadLocalModels}
            className="flex items-center gap-2 px-4 py-2 border rounded-md text-sm hover:bg-secondary"
          >
            <RefreshCw className="h-4 w-4" /> {t('common.refresh')}
          </button>
        </div>
      </div>

      {/* Downloads section */}
      {downloads.length > 0 && (
        <section className="border rounded-lg p-6 bg-card">
          <div className="flex items-center justify-between mb-4">
            <h3 className="font-semibold">{t('gh.queue')}</h3>
            <span className="text-xs text-muted-foreground">{t('gh.active', { n: downloads.length })}</span>
          </div>
          <div className="space-y-2">
            {downloads.map((d) => (
              <DownloadProgressBar key={d.download_id} download={d} />
            ))}
          </div>
        </section>
      )}

      <div className="grid grid-cols-1 lg:grid-cols-3 gap-6">
        {/* Left: HF Search */}
        <section className="border rounded-lg p-6 bg-card col-span-1 lg:col-span-2">
          <div className="flex gap-2 mb-6">
            <input
              type="text"
              placeholder={t('gh.searchPlaceholder')}
              value={searchQuery}
              onChange={(e) => setSearchQuery(e.target.value)}
              onKeyDown={(e) => e.key === 'Enter' && handleSearch()}
              className="flex-1 px-4 py-2 border rounded-md text-sm focus:outline-none focus:ring-2 focus:ring-primary"
            />
            <button
              onClick={handleSearch}
              disabled={loading}
              className="px-6 py-2 border rounded-md text-sm bg-primary text-primary-foreground disabled:opacity-50"
            >
              {loading ? <Loader2 className="h-4 w-4 animate-spin mr-2" /> : ''} {t('gh.search')}
            </button>
          </div>

          <div className="flex flex-wrap items-center justify-between gap-3 mb-3">
            <h3 className="font-semibold">
              {searchedQuery ? t('gh.results') : t(`gh.sort.${sort}`)}
            </h3>
            <div className="flex items-center gap-3 text-sm">
              <label className="flex items-center gap-2" title={t('gh.fitsHint')}>
                <input type="checkbox" checked={fits} disabled={loading} onChange={(e) => setFits(e.target.checked)} />
                {t('gh.fits')}
              </label>
              <select
                aria-label={t('gh.sortBy')}
                value={sort}
                disabled={loading}
                onChange={(e) => setSort(e.target.value)}
                className="px-2 py-1.5 border rounded-md bg-input"
              >
                {['downloads', 'likes', 'createdAt'].map((s) => (
                  <option key={s} value={s}>{t(`gh.sort.${s}`)}</option>
                ))}
              </select>
            </div>
          </div>

          <div className="space-y-2">
            {loading ? (
              <p className="text-muted-foreground">{t('gh.searching')}</p>
            ) : searchError ? (
              <p className="text-destructive">{searchError}</p>
            ) : searchResults.length === 0 ? (
              <p className="text-muted-foreground">{t('gh.noResults')}</p>
            ) : (
              searchResults.map((m) => (
                <div
                  key={m.model_id}
                  className="border p-3 rounded-md bg-secondary cursor-pointer hover:bg-secondary/50 transition-colors"
                  onClick={() => handleRepoSelect(m.model_id)}
                >
                  <div className="flex justify-between items-start mb-2">
                    <div className="font-bold flex items-center gap-2">
                      {m.model_id}
                      <a
                        href={m.url}
                        target="_blank"
                        rel="noreferrer"
                        onClick={(e) => e.stopPropagation()}
                        title={t('gh.hfPage')}
                        className="text-primary"
                      >
                        <ExternalLink className="h-3 w-3" />
                      </a>
                    </div>
                    <span className="text-xs text-muted-foreground">{t('gh.downloadsCount', { n: m.downloads?.toLocaleString(lang === 'tr' ? 'tr-TR' : 'en-US') })}</span>
                  </div>
                  <div className="flex gap-1 mb-2">
                    {m.tags?.slice(0, 3).map((tag) => (
                      <span key={tag} className="text-xs px-1.5 py-0.5 border rounded text-muted-foreground">
                        #{tag}
                      </span>
                    ))}
                  </div>
                  <div className="text-xs text-muted-foreground mb-2">
                    {[
                      t('gh.ggufFiles', { n: m.gguf_files.length }),
                      t('gh.likes', { n: (m.likes ?? 0).toLocaleString(lang === 'tr' ? 'tr-TR' : 'en-US') }),
                      m.created_at && new Date(m.created_at).toLocaleDateString(lang === 'tr' ? 'tr-TR' : 'en-US'),
                      m.min_gb != null && (m.min_gb === m.max_gb ? `${m.min_gb} GB` : `${m.min_gb}–${m.max_gb} GB`),
                    ].filter(Boolean).join(' · ')}
                  </div>
                  <button
                    onClick={(e) => {
                      e.stopPropagation();
                      handleRepoSelect(m.model_id);
                    }}
                    className="w-full px-3 py-1.5 border rounded-md text-sm text-primary hover:bg-primary/10"
                  >
                    <Folder className="h-3 w-3 mr-1" /> {t('gh.viewFiles')}
                  </button>
                </div>
              ))
            )}
          </div>
        </section>

        {/* Right: Repo details + Local models */}
        <section className="border rounded-lg p-6 bg-card col-span-1 lg:col-span-1 space-y-6">
          {selectedRepo ? (
            <>
              <h3 className="font-semibold">{t('gh.repo', { name: selectedRepo })}</h3>
              {!repoFiles ? (
                <p className="text-muted-foreground">{t('common.loading')}</p>
              ) : (
                <>
                  <h4 className="text-sm font-medium mb-2">{t('gh.standalone')}</h4>
                  <div className="space-y-2 mb-6">
                    {repoFiles.standalone.length === 0 ? (
                      <p className="text-xs text-muted-foreground">{t('gh.noStandalone')}</p>
                    ) : (
                      repoFiles.standalone.map((f) => (
                        <div
                          key={f.filename}
                          className="flex items-center justify-between p-2 bg-secondary rounded text-sm"
                        >
                          <span className="truncate">{f.filename}</span>
                          <a
                            href={`https://huggingface.co/${selectedRepo}/resolve/main/${hfPath(f.filename)}`}
                            target="_blank"
                            rel="noreferrer"
                            title={t('gh.directLink')}
                            className="text-primary mx-2"
                          >
                            <ExternalLink className="h-3 w-3" />
                          </a>
                          <button
                            onClick={() => handleDownload(selectedRepo, f.filename)}
                            disabled={downloading}
                            className="px-3 py-1 border rounded-md text-xs text-primary hover:bg-primary/10 disabled:opacity-50"
                          >
                            <Download className="h-3 w-3 mr-1" /> {t('gh.download')}
                          </button>
                        </div>
                      ))
                    )}
                  </div>

                  {repoFiles.split_groups.length > 0 && (
                    <>
                      <h4 className="text-sm font-medium mb-2">{t('gh.sharded')}</h4>
                      <div className="space-y-2 mb-6">
                        {repoFiles.split_groups.map((g) => (
                          <div key={g.base} className="border p-2 rounded-md bg-secondary">
                            <div className="font-bold text-sm mb-1">{g.base}</div>
                            <div className="text-xs text-muted-foreground mb-2">
                              {t('gh.parts', { n: g.parts.length })}
                            </div>
                            <div className="space-y-1 mb-2">
                              {g.parts.map((p) => (
                                <a
                                  key={p.filename}
                                  href={`https://huggingface.co/${selectedRepo}/resolve/main/${hfPath(p.filename)}`}
                                  target="_blank"
                                  rel="noreferrer"
                                  className="flex items-center gap-1 text-xs text-primary truncate"
                                >
                                  <ExternalLink className="h-3 w-3 shrink-0" /> {p.filename}
                                </a>
                              ))}
                            </div>
                            <button
                              onClick={() => handleDownload(selectedRepo, g.parts[0].filename)}
                              disabled={downloading}
                              className="w-full px-3 py-1 border rounded-md text-xs text-primary hover:bg-primary/10 disabled:opacity-50"
                            >
                              <Download className="h-3 w-3 mr-1" /> {t('gh.startPart1')}
                            </button>
                          </div>
                        ))}
                      </div>
                    </>
                  )}
                </>
              )}
              <button
                onClick={() => setSelectedRepo(null)}
                className="w-full px-4 py-2 border rounded-md text-sm text-muted-foreground hover:bg-secondary"
              >
                <X className="h-3 w-3 mr-1" /> {t('gh.close')}
              </button>
            </>
          ) : (
            <>
              <h3 className="font-semibold">{t('gh.localModels')}</h3>
              <div className="space-y-2">
                {localModels.length === 0 ? (
                  <p className="text-xs text-muted-foreground">{t('gh.noLocal')}</p>
                ) : (
                  localModels.map((m) => (
                    <div key={m.name} className="flex items-center justify-between p-2 bg-secondary rounded text-sm">
                      <span className="truncate mr-2">{m.name}</span>
                      <span className="text-xs text-muted-foreground">{formatBytes(m.size_bytes)}</span>
                    </div>
                  ))
                )}
              </div>
            </>
          )}
        </section>
      </div>
    </div>
  );
}
