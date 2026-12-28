import { AlertTriangle } from 'lucide-react';
import { useT } from '@/lib/i18n';
import { colorFor } from '@/lib/colors';
import { gibToGb } from '@/lib/utils';

/** Belleği kimin tuttuğunu gösteren yığılı çubuk (`/api/farm/status` içindeki `bellek`). */
export default function MemoryBar({ memory }) {
  const { t, lang } = useT();
  const gb = (v) => (v == null ? '–' : gibToGb(v).toLocaleString(lang === 'tr' ? 'tr-TR' : 'en-US'));
  const yuzde = memory?.toplam_gb ? Math.round((memory.kullanilan_gb / memory.toplam_gb) * 100) : 0;
  const dilimler = memory?.dilimler || [];
  const toplamDilim = dilimler.reduce((sum, d) => sum + d.gb, 0) || 1;

  return (
    <div className="memory rounded-xl border border-border bg-card p-5 space-y-2">
      <div className="flex flex-wrap justify-between gap-x-3 text-sm">
        <span className="text-muted-foreground">{t('farm.memory')}</span>
        <span className="memory-line font-mono">
          {t('farm.memLine', { used: gb(memory?.kullanilan_gb), total: gb(memory?.toplam_gb), pct: yuzde })}
        </span>
      </div>
      <div className="memory-track flex h-4 gap-0.5 rounded-pill bg-secondary overflow-hidden">
        {dilimler.map((d) => (
          <div
            key={d.id}
            title={`${d.ad} · ${gb(d.gb)} GB`}
            style={{ width: `${(d.gb / toplamDilim) * 100}%`, backgroundColor: colorFor(d.id) }}
          />
        ))}
      </div>
      <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground">
        {dilimler.map((d) => (
          <span key={d.id} className="flex items-center gap-1.5" style={d.id === 'system' ? { color: colorFor(d.id) } : undefined}>
            <span className="h-2.5 w-2.5 shrink-0 rounded-sm" style={{ backgroundColor: colorFor(d.id) }} />
            {d.ad} · {gb(d.gb)} GB
          </span>
        ))}
      </div>
      {yuzde > 90 && (
        <div className="flex items-center gap-2 text-sm text-destructive">
          <AlertTriangle className="h-4 w-4" />
          {t('farm.memFull')}
        </div>
      )}
    </div>
  );
}
