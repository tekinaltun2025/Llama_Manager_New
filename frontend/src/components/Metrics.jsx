import { useId, useState } from 'react';
import { AlertTriangle } from 'lucide-react';
import { hardwareApi } from '@/lib/api';
import { useModelStore } from '@/store';
import { useT } from '@/lib/i18n';
import { useMetrics, useTheme } from '@/lib/theme';
import { usePoll } from '@/hooks/usePoll';
import { colorFor } from '@/lib/colors';
import { gibToGb } from '@/lib/utils';
import { num, useWidth } from '@/components/UsageCharts';

// Ana sayfanın bellek, GPU ve CPU bölümü: üç yerleşim (Ayarlar), her tasarımda ayrı şekil.
// parts: [[yüzde genişlik, renk], …]; value: ibrenin yeri (yüzde), bilinmiyorsa null.
const P = 'hsl(var(--primary))';
const TR = 'hsl(var(--secondary))';
const FG = 'hsl(var(--foreground))';
const MU = 'hsl(var(--muted-foreground))';
const CARD = 'hsl(var(--card))';
const GLASS = 'hsl(var(--input) / 0.65)';
const RIM = 'rgb(220 238 255 / 0.55)';
const PANEL = 'rounded-xl border border-border bg-card';

const useUid = () => useId().replaceAll(':', '');
const pt = (cx, cy, r, a) => `${(cx + r * Math.cos(a)).toFixed(2)} ${(cy + r * Math.sin(a)).toFixed(2)}`;
const arc = (cx, cy, r, a, b) => `M${pt(cx, cy, r, a)}A${r} ${r} 0 ${b - a > Math.PI ? 1 : 0} 1 ${pt(cx, cy, r, b)}`;
// Dilimlerin başlangıcı eklenmiş hâli
const stack = (parts) => {
  let o = 0;
  return parts.map(([v, c]) => ({ from: o, to: (o += v), v, c }));
};
// Parçalı şekillerde (blok, kare) ortası hangi dilime düşüyorsa o renk
const colorAt = (parts, p) => stack(parts).find((s) => p > s.from && p <= s.to)?.c || TR;
// Sıvı ve tüp: en uzun dilim en altta çizilir
const layers = (parts) => stack(parts).filter((s) => s.v > 0).reverse();
// Küçücük dilim kaybolmasın: her dilim en az `min` olur, fark en büyüklerden alınır (toplam aynı kalır)
const fit = (parts, wanted) => {
  if (parts.length < 2) return parts;
  // çok sayıda minik dilim toplamı şişirmesin
  const min = Math.min(wanted, parts.reduce((s, [v]) => s + v, 0) / (parts.filter(([v]) => v > 0).length || 1));
  const out = parts.map(([v, c]) => [v > 0 ? Math.max(v, min) : v, c]);
  let extra = out.reduce((s, [v], i) => s + v - parts[i][0], 0);
  for (const p of [...out].sort((a, b) => b[0] - a[0])) {
    const cut = Math.max(0, Math.min(extra, p[0] - min));
    p[0] -= cut;
    extra -= cut;
  }
  return out;
};

const Svg = ({ w, h, children }) => (
  <svg width={w} height={h} viewBox={`0 0 ${w} ${h}`} aria-hidden="true">{children}</svg>
);

/* ---------- A: göstergeler ---------- */
function Dial({ parts, value }) {
  const A = (p) => Math.PI * (1 + p / 100);
  return (
    <Svg w={160} h={90}>
      <path d={arc(80, 82, 62, Math.PI, 2 * Math.PI)} fill="none" stroke={TR} strokeWidth="12" />
      {stack(fit(parts, 1.5)).map((s, i) => s.v > 0 && (
        <path key={i} d={arc(80, 82, 62, A(s.from) + (s.from && s.v > 2 ? 0.03 : 0), A(s.to))} fill="none" stroke={s.c} strokeWidth="12" />
      ))}
      {Array.from({ length: 11 }, (_, i) => (
        <path key={i} d={`M${pt(80, 82, 72, A(i * 10))}L${pt(80, 82, i % 5 ? 76 : 79, A(i * 10))}`} stroke={MU} strokeWidth="1" />
      ))}
      {value != null && <path d={`M80 82L${pt(80, 82, 52, A(value))}`} stroke={FG} strokeWidth="2" strokeLinecap="round" />}
      <circle cx="80" cy="82" r="4.5" fill={FG} />
    </Svg>
  );
}

function Ring({ parts, text }) {
  const A = (p) => Math.PI * ((2 * p) / 100 - 0.5);
  return (
    <Svg w={116} h={116}>
      <circle cx="58" cy="58" r="48" fill="none" stroke={TR} strokeWidth="11" />
      {stack(fit(parts, 1)).map((s, i) => {
        if (s.v <= 0) return null;
        const a = A(s.from) + (s.from && s.v > 2 ? 0.05 : 0);
        // tam turda başlangıç ve bitiş çakışır, yay çizilmez
        return <path key={i} d={arc(58, 58, 48, a, Math.min(A(s.to), a + 2 * Math.PI - 0.001))} fill="none" stroke={s.c} strokeWidth="11" />;
      })}
      <text x="58" y="66" textAnchor="middle" style={{ fontSize: 24, fontWeight: 600, fill: FG }}>{text}</text>
    </Svg>
  );
}

function Column({ parts }) {
  const cells = fit(parts, 5.005);
  return (
    <Svg w={82} h={120}>
      {Array.from({ length: 20 }, (_, i) => (
        <rect key={i} x="0" y={114 - i * 6} width="54" height="4" fill={colorAt(cells, (i + 0.5) * 5)} />
      ))}
      {[[0, 118], [50, 64], [100, 9]].map(([k, y]) => <text key={k} x="60" y={y}>{k}</text>)}
    </Svg>
  );
}

const Shine = ({ id, stops }) => (
  <linearGradient id={id} x1="0" y1="0" x2="0" y2="1">
    {stops.map(([offset, color, opacity]) => <stop key={offset} offset={offset} stopColor={color} stopOpacity={opacity} />)}
  </linearGradient>
);

function Orb({ parts }) {
  const id = useUid();
  return (
    <Svg w={116} h={116}>
      <defs>
        <clipPath id={id}><circle cx="58" cy="58" r="54" /></clipPath>
        <Shine id={`${id}g`} stops={[[0, '#fff', 0.38], [0.45, '#fff', 0]]} />
      </defs>
      <circle cx="58" cy="58" r="54" fill={GLASS} />
      <g clipPath={`url(#${id})`}>
        {layers(fit(parts, 3.7)).map((s, i) => {
          const y = 112 - s.to * 1.08;
          // komşu dilimler aynı renkte olabilir: aralarına ince çizgi (en alttaki katmana değil)
          return <path key={i} d={`M0 ${y}Q29 ${y - 7} 58 ${y}T116 ${y}V116H0Z`} fill={s.c} fillOpacity="0.92" stroke={i ? CARD : undefined} strokeWidth="1.5" />;
        })}
        <ellipse cx="58" cy="26" rx="38" ry="20" fill={`url(#${id}g)`} />
      </g>
      <circle cx="58" cy="58" r="54" fill="none" stroke={RIM} strokeWidth="1.5" />
    </Svg>
  );
}

const GAUGE = { daylight: Dial, classic: Ring, control: Column, glass: Orb };

/* ---------- B: büyük bellek ---------- */
// Geniş şekiller ölçülen piksel genişliğinde çizilir: yazılar her ekranda 11px kalır
function Wide({ h, children }) {
  const [ref, width] = useWidth();
  return <div ref={ref} className="m-wide" style={{ height: h }}>{width > 0 && children(width)}</div>;
}

function Bar({ w, h, parts, r, gap = 2 }) {
  const id = useUid();
  return (
    <>
      <clipPath id={id}><rect width={w} height={h} rx={r} /></clipPath>
      <g clipPath={`url(#${id})`}>
        <rect width={w} height={h} fill={TR} />
        {stack(fit(parts, ((gap + 2) / w) * 100)).map((s, i) => (
          <rect key={i} x={(s.from / 100) * w} width={s.v > 0 ? Math.max(2, (s.v / 100) * w - gap) : 0} height={h} fill={s.c} />
        ))}
      </g>
    </>
  );
}

function Tube({ w, h, parts }) {
  const id = useUid();
  const r = h / 2;
  return (
    <>
      <defs>
        <clipPath id={id}><rect x="1" y="1" width={w - 2} height={h - 2} rx={r - 1} /></clipPath>
        <Shine id={`${id}g`} stops={[[0, '#fff', 0.5], [0.5, '#fff', 0.04], [1, '#000', 0.14]]} />
      </defs>
      <g clipPath={`url(#${id})`}>
        <rect width={w} height={h} fill={GLASS} />
        {layers(fit(parts, 400 / w)).map((s, i) => <rect key={i} x={-r} width={(s.to / 100) * w + r} height={h} rx={r} fill={s.c} stroke={i ? CARD : undefined} strokeWidth="1.5" />)}
        <rect width={w} height={h} fill={`url(#${id}g)`} />
      </g>
      <rect x="1" y="1" width={w - 2} height={h - 2} rx={r - 1} fill="none" stroke={RIM} />
    </>
  );
}

// Gün ışığı cetveli: büyük adım toplamın dörtte birine en yakın 2'nin kuvveti
function Ruler({ w, parts, total, lang }) {
  const major = total > 0 ? 2 ** Math.round(Math.log2(total / 4)) : 0;
  const minor = major / 8;
  const x = (g) => Math.min(w - 0.5, Math.max(0.5, (g / total) * w));
  return (
    <Svg w={w} h={64}>
      <Bar w={w} h={34} parts={parts} r={2} />
      {major > 0 && Array.from({ length: Math.floor(total / minor) + 1 }, (_, i) => {
        const g = i * minor;
        const big = i % 8 === 0;
        return (
          <g key={i}>
            <path d={`M${x(g)} 38v${big ? 10 : i % 4 ? 4 : 7}`} stroke={MU} />
            {big && total - g >= 0.4 * major && <text x={x(g)} y="61" textAnchor={g ? 'middle' : 'start'}>{num(g, lang)}</text>}
          </g>
        );
      })}
      {major > 0 && (
        <>
          <path d={`M${w - 0.5} 38v10`} stroke={MU} />
          <text x={w} y="61" textAnchor="end">{num(total, lang)} GB</text>
        </>
      )}
    </Svg>
  );
}

// Klasik ızgara: 128 kare, her biri belleğin 1/128'i
function Grid({ w, parts }) {
  const cells = fit(parts, 100.1 / 128);
  const pitch = w / (32 - 0.155);
  const size = pitch * 0.845;
  return (
    <Svg w={w} h={3 * pitch + size}>
      {Array.from({ length: 128 }, (_, i) => (
        <rect key={i} x={Math.floor(i / 4) * pitch} y={(i % 4) * pitch} width={size} height={size} rx={Math.min(4, size * 0.23)} fill={colorAt(cells, ((i + 0.5) / 128) * 100)} />
      ))}
    </Svg>
  );
}

function BigMemory({ theme, parts, total, lang }) {
  if (theme === 'classic') {
    // yükseklik genişliğe bağlı
    return <Wide>{(w) => <Grid w={w} parts={parts} />}</Wide>;
  }
  if (theme === 'control') {
    return (
      <Wide h={70}>{(w) => (
        <Svg w={w} h={70}>
          <Bar w={w} h={70} parts={parts} r={0} />
          {Array.from({ length: 9 }, (_, i) => <rect key={i} x={((i + 1) * w) / 10 - 1} y="58" width="2" height="12" fill={CARD} />)}
        </Svg>
      )}</Wide>
    );
  }
  if (theme === 'glass') return <Wide h={58}>{(w) => <Svg w={w} h={58}><Tube w={w} h={58} parts={parts} /></Svg>}</Wide>;
  return <Wide h={64}>{(w) => <Ruler w={w} parts={parts} total={total} lang={lang} />}</Wide>;
}

function SmallBar({ theme, parts, value }) {
  if (theme === 'classic') return <Wide h={14}>{(w) => <Svg w={w} h={14}><Bar w={w} h={14} parts={parts} r={7} gap={0} /></Svg>}</Wide>;
  if (theme === 'glass') return <Wide h={24}>{(w) => <Svg w={w} h={24}><Tube w={w} h={24} parts={parts} /></Svg>}</Wide>;
  if (theme === 'control') {
    return (
      <Wide h={20}>{(w) => (
        <Svg w={w} h={20}>
          {Array.from({ length: 20 }, (_, i) => {
            const pitch = w / (20 - 3 / 16);
            return <rect key={i} x={i * pitch} width={(pitch * 13) / 16} height="20" fill={value != null && (i + 0.5) * 5 <= value ? P : TR} />;
          })}
        </Svg>
      )}</Wide>
    );
  }
  return (
    <Wide h={28}>{(w) => {
      const x = 6 + ((value || 0) / 100) * (w - 12);
      return (
        <Svg w={w} h={28}>
          <path d={`M6 14H${w - 6}`} stroke={TR} strokeWidth="4" />
          {Array.from({ length: 11 }, (_, i) => <path key={i} d={`M${6 + (i * (w - 12)) / 10} 19v${i % 5 ? 4 : 7}`} stroke={MU} />)}
          {value != null && (
            <>
              <path d={`M6 14H${x}`} stroke={P} strokeWidth="4" />
              <path d={`M${x} 11l-6-10h12z`} fill={FG} />
            </>
          )}
        </Svg>
      );
    }}</Wide>
  );
}

/* ---------- C: son 5 dakika ---------- */
const HH = 84;
const SPAN = 300; // sn
const BREAK = 20; // sn: bundan uzun boşlukta çizgi kopar
const yy = (v) => HH - 2 - (v / 100) * (HH - 6);

// Kontrol odası: 10 saniyelik 30 sütun, örneklerin ortalaması
function columns(points, start) {
  const sums = Array.from({ length: 30 }, () => []);
  for (const p of points) sums[Math.min(29, Math.floor((p.t - start) / 10))].push(p.v);
  return sums.flatMap((v, i) => (v.length ? [{ i, t: start + (i + 0.5) * 10, v: v.reduce((a, b) => a + b, 0) / v.length }] : []));
}

function Curve({ w, theme, points, start }) {
  const id = useUid();
  const x = (t) => ((t - start) / SPAN) * (w - 6);
  const glass = theme === 'glass';
  const segments = [];
  points.forEach((p, i) => {
    if (!i || p.t - points[i - 1].t > BREAK) segments.push([]);
    segments[segments.length - 1].push([x(p.t), yy(p.v)]);
  });
  const line = (s) =>
    s.map(([px, py], i) => {
      if (!i) return `M${px} ${py}`;
      const [qx, qy] = s[i - 1];
      return glass ? `C${(qx + px) / 2} ${qy} ${(qx + px) / 2} ${py} ${px} ${py}` : `L${px} ${py}`;
    }).join('');
  const last = points[points.length - 1];
  return (
    <>
      {[0, 50, 100].map((g) => <path key={g} d={`M0 ${yy(g)}H${w}`} stroke="hsl(var(--border))" />)}
      {glass && <defs><Shine id={id} stops={[[0, P, 0.6], [1, P, 0.04]]} /></defs>}
      {segments.map((s, i) => s.length === 1 ? (
        <circle key={i} cx={s[0][0]} cy={s[0][1]} r="2" fill={P} />
      ) : (
        <g key={i}>
          <path d={`${line(s)}V${yy(0)}H${s[0][0]}Z`} fill={glass ? `url(#${id})` : P} fillOpacity={glass ? 1 : theme === 'classic' ? 0.35 : 0.12} />
          <path d={line(s)} fill="none" stroke={P} strokeWidth="2" strokeLinejoin="round" style={glass ? { filter: `drop-shadow(0 0 5px ${P})` } : undefined} />
        </g>
      ))}
      <circle cx={x(last.t)} cy={yy(last.v)} r="4.5" fill={P} stroke={CARD} strokeWidth="2" />
    </>
  );
}

function Chart({ theme, history, field }) {
  const { t } = useT();
  const [spot, setSpot] = useState(null); // imlecin penceredeki yeri (0-1): veri kayınca da aynı yer
  const start = (history?.now || 0) - SPAN;
  let points = (history?.samples || []).filter((s) => s.t >= start && s[field] != null).map((s) => ({ t: s.t, v: s[field] }));
  if (theme === 'control') points = columns(points, start);
  const at = spot == null ? null : start + spot * SPAN;
  const hit = at == null ? null : points.reduce((best, p) => (!best || Math.abs(p.t - at) < Math.abs(best.t - at) ? p : best), null);
  const shown = hit && Math.abs(hit.t - at) <= BREAK ? hit : null;
  const ago = shown ? Math.round((history.now - at) / 60) : 0;
  const move = (w) => (e) => {
    const px = e.clientX - e.currentTarget.getBoundingClientRect().left;
    setSpot(px / (theme === 'control' ? w : w - 6));
  };
  return (
    <div className="min-w-0">
      <Wide h={HH}>{(w) => !points.length ? (
        <div className="m-empty m-sub">{t('home.noHistory')}</div>
      ) : (
        <svg width={w} height={HH} aria-hidden="true" onPointerMove={move(w)} onPointerDown={move(w)} onPointerLeave={() => setSpot(null)}>
          {theme === 'control' ? (
            <>
              {Array.from({ length: 30 }, (_, i) => (
                <rect key={i} x={(i * w) / 30} y={yy(100)} width={w / 30 - 2} height={yy(0) - yy(100)} fill={TR} opacity="0.55" />
              ))}
              {points.map((p) => {
                const h = Math.max(2, yy(0) - yy(p.v));
                return <rect key={p.i} x={(p.i * w) / 30} y={yy(0) - h} width={w / 30 - 2} height={h} fill={P} />;
              })}
            </>
          ) : (
            <Curve w={w} theme={theme} points={points} start={start} />
          )}
        </svg>
      )}</Wide>
      <div className="m-axis">
        <span>{t('home.minAgo', { n: 5 })}</span>
        <span className="m-at">{shown && `${ago ? t('home.minAgo', { n: ago }) : t('home.now')}: ${t('home.pct', { n: Math.round(shown.v) })}`}</span>
        <span>{t('home.now')}</span>
      </div>
    </div>
  );
}

/* ---------- veri ve yerleşimler ---------- */
function useData(memory) {
  const { t, lang } = useT();
  const hw = useModelStore((s) => s.hardware);
  const known = hw.ram_total > 0; // ilk telemetri gelmeden sıfır gösterilmez
  const gb = (v) => num(gibToGb(v), lang);
  const pct = (v) => (v == null ? '–' : t('home.pct', { n: Math.round(v) }));
  const one = (v) => ({ value: v, parts: v == null ? [] : [[v, P]] });

  const total = memory ? memory.toplam_gb : known ? hw.ram_total / 1024 : null;
  const used = memory ? memory.kullanilan_gb : known ? hw.ram_used / 1024 : null;
  const slices = memory
    ? [...memory.dilimler].sort((a, b) => (a.id === 'free') - (b.id === 'free'))
    : known ? [{ id: 'system', gb: used }, { id: 'free', gb: Math.max(0, total - used) }] : [];
  const sum = slices.reduce((s, d) => s + d.gb, 0) || 1;
  const parts = slices.filter((d) => d.id !== 'free').map((d) => [(d.gb / sum) * 100, colorFor(d.id)]);

  const vram = known && hw.gpu_backend !== 'ROCm/UMA' && hw.vram_total > 0;
  return {
    lang,
    pct,
    mem: {
      name: t('farm.memory'),
      value: total ? Math.min(100, parts.reduce((s, [v]) => s + v, 0)) : null,
      parts,
      percent: total ? (used / total) * 100 : null,
      used: total ? gb(used) : '–',
      total: total ? gb(total) : '–',
      totalGb: total ? gibToGb(total) : 0,
      legend: memory ? slices.map((d) => ({ ...d, text: `${d.ad} ${gb(d.gb)}\u00a0GB` })) : [],
    },
    gpu: {
      name: 'GPU',
      hint: hw.gpu_name || undefined,
      ...one(known ? hw.gpu_util ?? null : null),
      subs: [
        known && hw.gpu_temp != null && `${num(hw.gpu_temp, lang)} °C`,
        vram && `VRAM ${gb(hw.vram_used / 1024)} / ${gb(hw.vram_total / 1024)} GB`,
      ].filter(Boolean),
    },
    cpu: {
      name: 'CPU',
      ...one(known ? hw.cpu_percent : null),
      subs: known && hw.cpu_cores > 0 ? [t('home.threads', { n: hw.cpu_cores })] : [],
    },
  };
}

function Legend({ items }) {
  if (!items.length) return null;
  return (
    <div className="m-leg">
      {items.map((d) => (
        <span key={d.id}>
          <i className={d.id === 'free' ? 'm-free' : undefined} style={{ background: colorFor(d.id) }} />
          {d.text}
        </span>
      ))}
    </div>
  );
}

function Full({ percent }) {
  const { t } = useT();
  if (!(Math.round(percent) > 90)) return null;
  return (
    <div className="flex items-center gap-2 text-sm text-destructive">
      <AlertTriangle className="h-4 w-4 shrink-0" />
      {t('farm.memFull')}
    </div>
  );
}

function Gauges({ theme, data }) {
  const { mem, gpu, cpu, pct } = data;
  const Shape = GAUGE[theme];
  const classic = theme === 'classic';
  return (
    <div className="m-row m-joined">
      <div className={`${PANEL} m-cell m-mem`}>
        <Shape parts={mem.parts} value={mem.value} text={pct(mem.percent)} />
        <div className="m-text">
          <div className="m-lab">{mem.name}</div>
          {classic ? (
            <div className="m-val m-one">{mem.used} GB <small>/ {mem.total} GB</small><span className="sr-only">{pct(mem.percent)}</span></div>
          ) : (
            <div className="m-val">{pct(mem.percent)} <small>{mem.used} / {mem.total} GB</small></div>
          )}
          <Legend items={mem.legend} />
          <Full percent={mem.percent} />
        </div>
      </div>
      {[gpu, cpu].map((m) => (
        <div key={m.name} className={`${PANEL} m-cell`} title={m.hint}>
          <Shape parts={m.parts} value={m.value} text={pct(m.value)} />
          <div className="m-text">
            <div className="m-lab">{m.name}</div>
            <div className={classic ? 'sr-only' : 'm-val'}>{pct(m.value)}</div>
            <div className="m-sub">{m.subs.map((s) => <div key={s}>{s}</div>)}</div>
          </div>
        </div>
      ))}
    </div>
  );
}

function BigLayout({ theme, data }) {
  const { mem, gpu, cpu, pct, lang } = data;
  return (
    <div className="m-row">
      <div className={`${PANEL} m-big`}>
        <div className="m-line">
          <span className="m-lab">{mem.name}</span>
          <span className="m-val">{mem.used} / {mem.total} GB <small>{pct(mem.percent)}</small></span>
        </div>
        <BigMemory theme={theme} parts={mem.parts} total={mem.totalGb} lang={lang} />
        <Legend items={mem.legend} />
        <Full percent={mem.percent} />
      </div>
      <div className="m-two">
        {[gpu, cpu].map((m) => (
          <div key={m.name} className={`${PANEL} m-small`} title={m.hint}>
            <div className="m-line">
              <span className="m-lab">{m.name}</span>
              <span className="m-sub">{m.subs.join(', ')}</span>
              <span className="m-val">{pct(m.value)}</span>
            </div>
            <SmallBar theme={theme} parts={m.parts} value={m.value} />
          </div>
        ))}
      </div>
    </div>
  );
}

// Yalnızca C seçiliyken bağlanır, yoklama da yalnızca o zaman çalışır
function HistoryLayout({ theme, data }) {
  const { mem, gpu, cpu, pct } = data;
  const [history, setHistory] = useState(null);
  // tek başarısız yoklama grafikleri silmez; hata 20 sn'yi aşarsa boş durum
  usePoll(() => hardwareApi.history().then(
    (r) => setHistory({ ...r.data, got: Date.now() }),
    () => setHistory((h) => (h && Date.now() - h.got > 20000 ? null : h)),
  ), 5000);
  return (
    <div className="m-row m-joined">
      <div className={`${PANEL} m-chart m-mem`}>
        <div className="m-line">
          <span className="m-lab">{mem.name}</span>
          <span className="m-val">{pct(mem.percent)} <small>{mem.used} / {mem.total} GB</small></span>
        </div>
        <Chart theme={theme} history={history} field="ram" />
        <Legend items={mem.legend} />
        <Full percent={mem.percent} />
      </div>
      {[[gpu, 'gpu'], [cpu, 'cpu']].map(([m, field]) => (
        <div key={field} className={`${PANEL} m-chart`} title={m.hint}>
          <div className="m-line">
            <span className="m-lab">{m.name}</span>
            <span className="m-val">{pct(m.value)}</span>
          </div>
          <Chart theme={theme} history={history} field={field} />
          <div className="m-sub">{m.subs.join(', ')}</div>
        </div>
      ))}
    </div>
  );
}

const LAYOUT = { gauges: Gauges, memory: BigLayout, history: HistoryLayout };

/** `memory`: `/api/farm/status` içindeki `bellek`; yoksa donanım telemetrisindeki RAM gösterilir. */
export default function Metrics({ memory }) {
  const { t } = useT();
  const theme = useTheme((s) => s.theme);
  const metrics = useMetrics((s) => s.metrics);
  const data = useData(memory);
  const Layout = LAYOUT[metrics];
  return (
    <section className={`metrics m-${metrics}`} aria-label={t('home.resources')}>
      <Layout theme={theme} data={data} />
    </section>
  );
}
