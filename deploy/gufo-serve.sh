#!/usr/bin/env bash
# Gufo sunucusunu panelde seçilen modelle açar (llama-swap bu betiği çalıştırır).
#
#   gufo-serve.sh <gufo ikilisi> <seçim dosyası> [sabit gufo argümanları...]
#
# Seçim dosyasında satır başına bir argüman vardır; panel yazar.
set -euo pipefail

gufo="$1" secim="$2"
shift 2
[ -s "$secim" ] || { echo "No Gufo model selected ($secim). Pick one on the Farm page." >&2; exit 1; }
mapfile -t A < "$secim"

# Koruma: GPU belleği cgroup sınırına (MemoryMax) sayılmaz. Boş bellek art arda iki ölçümde sınırın
# altındaysa masaüstü kilitlenmeden bu süreç öldürülür. PID exec'ten sonra da aynı kalır.
sinir_gb=${GUFO_MIN_FREE_GB:-12}
[[ $sinir_gb =~ ^[0-9]+$ ]] || sinir_gb=12  # geçersiz değer korumayı kapatmasın
sinir_kb=$((10#$sinir_gb * 1024 * 1024))
(
  az=0
  while kill -0 $$ 2>/dev/null; do
    while read -r ad kb _; do [ "$ad" = MemAvailable: ] && break; done < /proc/meminfo
    if [ "$kb" -lt "$sinir_kb" ]; then az=$((az + 1)); else az=0; fi
    if [ "$az" -ge 2 ]; then
      logger -t gufo-serve "free memory below limit (${kb} kB), Gufo stopped" || true
      kill -9 $$
    fi
    sleep 0.5
  done
) </dev/null >/dev/null 2>&1 &
echo 1000 > /proc/self/oom_score_adj  # bellek biterse çekirdek önce Gufo'yu kapatsın

exec env -u HSA_OVERRIDE_GFX_VERSION -u HSA_ENABLE_SDMA -u LD_LIBRARY_PATH "$gufo" serve llm "$@" "${A[@]}"
