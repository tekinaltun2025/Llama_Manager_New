/** API bellek değerleri GiB'dir; ekranda sistem izleyicisi gibi GB (1000'lik) gösterilir. */
export const gibToGb = (v) => (v == null ? v : Math.round(((v * 1024 ** 3) / 1e9) * 10) / 10);

export function formatBytes(bytes, decimals = 2) {
  if (bytes === 0) return '0 Bytes';
  const k = 1000;
  const dm = decimals < 0 ? 0 : decimals;
  const sizes = ['Bytes', 'KB', 'MB', 'GB', 'TB'];
  const i = Math.floor(Math.log(bytes) / Math.log(k));
  return parseFloat((bytes / Math.pow(k, i)).toFixed(dm)) + ' ' + sizes[i];
}

/** Modelin diski. Açılır listede yalnızca metin gösterilebildiği için simge bir karakterdir. */
export const diskIcon = (harici) => (harici ? '🔌' : '💻');
