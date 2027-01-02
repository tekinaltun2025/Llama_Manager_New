import { useState } from 'react';
import { speechApi } from '@/lib/api';
import { useT } from '@/lib/i18n';
import { usePoll } from '@/hooks/usePoll';

const ROZET = 'rounded-pill border border-border px-2 py-0.5';
const CIHAZ = { gpu: 'GPU', cpu: 'CPU', npu: 'NPU' };

// Dış uygulamanın STT/TTS modelleri: yalnız gösterilir, başlat/durdur yok.
// farm-* sınıfları model kartlarıyla aynı tema düzenini verir.
export default function SpeechModels() {
  const { t } = useT();
  const [data, setData] = useState(null);
  usePoll(
    () => speechApi.list().then(
      (r) => setData(r.data),
      // panel yanıt vermiyorsa eski "On" rozetleri kalmasın
      () => setData(null),
    ),
    5000,
  );
  // kimlik hatasında liste hiç görülmemiş olsa da not gösterilir
  if (!data?.models?.length && !data?.source_error) return null;
  return (
    <section className="space-y-3">
      <h2 className="text-lg font-semibold">
        {t('speech.title')}{data.app && ` — ${data.app}`}
        {!data.source_online && <span className="ml-2 text-sm font-normal text-muted-foreground">({t(data.source_error === 'auth' ? 'speech.auth' : 'speech.offline')})</span>}
      </h2>
      {data.models.length > 0 && (
        <div className="farm-list grid gap-3 md:grid-cols-2">
          {data.models.map((m) => (
            <div key={m.id} data-state={m.running ? 'acik' : 'kapali'} className="farm-card rounded-xl border border-border bg-card p-4 space-y-3">
              <div className="farm-head flex items-start justify-between gap-2">
                <div className="min-w-0 [overflow-wrap:anywhere]">
                  <div className="font-semibold">{m.name}</div>
                  {m.detail && <div className="text-xs text-muted-foreground">{m.detail}</div>}
                </div>
                <span className={`shrink-0 rounded-pill px-2.5 py-0.5 text-xs font-medium ${m.running ? 'bg-success-strong/15 text-success' : 'bg-secondary text-muted-foreground'}`}>
                  {t(m.running ? 'farm.state.acik' : 'farm.state.kapali')}
                </span>
              </div>
              <div className="farm-model flex flex-wrap gap-1.5 text-xs text-muted-foreground">
                {m.kind && <span className={ROZET}>{m.kind.toUpperCase()}</span>}
                {m.role && <span className={ROZET}>{t(`speech.role.${m.role}`)}</span>}
                {m.device && <span className={ROZET}>{CIHAZ[m.device] || t('speech.device.cloud')}</span>}
                {m.location === 'cloud' && m.device !== 'cloud' && <span className={ROZET}>{t('speech.device.cloud')}</span>}
              </div>
            </div>
          ))}
        </div>
      )}
    </section>
  );
}
