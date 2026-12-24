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
exec env -u HSA_OVERRIDE_GFX_VERSION -u HSA_ENABLE_SDMA -u LD_LIBRARY_PATH "$gufo" serve llm "$@" "${A[@]}"
