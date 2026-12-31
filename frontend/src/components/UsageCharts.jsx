import { useEffect, useRef, useState } from 'react';
import { useT } from '@/lib/i18n';
import { colorFor } from '@/lib/colors';

const H = 200;
const LEFT = 44;
const TOP = 8;
const BOTTOM = 22;
const PLOT = H - TOP - BOTTOM;
const GAP = 10; // sn: bundan uzun boşlukta çizgi kopar
const GRID = 'hsl(var(--border))';
const AXIS = { fill: 'hsl(var(--muted-foreground))', fontSize: 11 };

export const locale = (lang) => (lang === 'tr' ? 'tr-TR' : 'en-US');
export const num = (n, lang) => n.toLocaleString(locale(lang), { maximumFractionDigits: 1 });

export function useWidth() {
  const ref = useRef(null);
  const [width, setWidth] = useState(0);
  useEffect(() => {
    const ro = new ResizeObserver(([e]) => setWidth(Math.floor(e.contentRect.width)));
    ro.observe(ref.current);
    return () => ro.disconnect();
  }, []);
  return [ref, width];
}

// 1, 2, 5 x 10^n basamaklı, en çok dört ızgara aralığı
function scale(max) {
  const raw = Math.max(max, 4) / 4;
  const pow = 10 ** Math.floor(Math.log10(raw));
  const step = [1, 2, 5, 10].find((s) => s * pow >= raw) * pow;
  const n = Math.max(1, Math.ceil(max / step));
  return { top: step * n, ticks: Array.from({ length: n + 1 }, (_, i) => i * step) };
}

function YAxis({ ticks, top, width, lang }) {
  const fmt = new Intl.NumberFormat(locale(lang), top >= 10000 ? { notation: 'compact' } : {});
  return ticks.map((v) => {
    const y = TOP + PLOT - (v / top) * PLOT;
    return (
      <g key={v}>
        <line x1={LEFT} x2={width} y1={y} y2={y} stroke={GRID} strokeWidth="1" />
        <text x={LEFT - 6} y={y + 4} textAnchor="end" style={AXIS} className="tabular-nums">{fmt.format(v)}</text>
      </g>
    );
  });
}

function Tooltip({ x, width, title, rows, line }) {
  return (
    <div
      role="status"
      className="pointer-events-none absolute top-0 z-10 max-w-[75%] rounded-md border border-border bg-card px-2.5 py-1.5 text-xs shadow-lg"
      style={x > width / 2 ? { right: width - x + 8 } : { left: x + 8 }}
    >
      <div className="text-muted-foreground">{title}</div>
      {rows.map((r) => (
        <div key={r.key} className="flex items-center gap-1.5">
          {r.color && <span className={`shrink-0 ${line ? 'h-0.5 w-3' : 'h-2.5 w-2.5 rounded-sm'}`} style={{ backgroundColor: r.color }} />}
          <span className="whitespace-nowrap font-semibold tabular-nums">{r.value}</span>
          <span className="min-w-0 text-muted-foreground [overflow-wrap:anywhere]">{r.name}</span>
        </div>
      ))}
    </div>
  );
}

export function Legend({ ids, names, line }) {
  return (
    <div className="flex flex-wrap gap-x-4 gap-y-1 text-xs text-muted-foreground">
      {ids.map((id) => (
        <span key={id} className="flex items-center gap-1.5">
          <span className={line ? 'h-0.5 w-3' : 'h-2.5 w-2.5 rounded-sm'} style={{ backgroundColor: colorFor(id) }} />
          {names[id] || id}
        </span>
      ))}
    </div>
  );
}

const Empty = ({ text }) => <div className="flex h-24 items-center justify-center text-sm text-muted-foreground">{text}</div>;

/** Son 10 dakikanın token/sn çizgisi, model başına bir çizgi. */
export function SpeedChart({ series, now, names }) {
  const { t, lang } = useT();
  const [ref, width] = useWidth();
  const [at, setAt] = useState(null); // imlecin zamanı
  const ids = [...new Set(series.flatMap((p) => Object.keys(p.h)))].sort();
  const { top, ticks } = scale(Math.max(0, ...series.flatMap((p) => Object.values(p.h))));
  const x = (s) => LEFT + ((s - (now - 600)) / 600) * (width - LEFT - 6);
  const y = (v) => TOP + PLOT - (v / top) * PLOT;

  // boşluklarda ayrı parçalar; sıfıra bağlanmaz
  const parts = (id) => {
    const out = [];
    let last = -Infinity;
    for (const p of series) {
      if (!(id in p.h)) continue;
      if (p.t - last > GAP) out.push([]);
      out[out.length - 1].push([x(p.t), y(p.h[id])]);
      last = p.t;
    }
    return out;
  };

  const nearest = (s) =>
    series.reduce((best, p, i) => (Math.abs(p.t - s) < Math.abs(series[best].t - s) ? i : best), 0);
  const index = at == null || !series.length ? null : nearest(at);
  const point = index == null ? null : series[index];

  const move = (e) => {
    const px = e.clientX - e.currentTarget.getBoundingClientRect().left;
    setAt(now - 600 + ((px - LEFT) / (width - LEFT - 6)) * 600);
  };
  const key = (e) => {
    const step = { ArrowLeft: -1, ArrowRight: 1 }[e.key];
    if (!step || !point) return;
    e.preventDefault();
    setAt(series[Math.min(series.length - 1, Math.max(0, index + step))].t);
  };

  return (
    <div ref={ref} className="relative min-w-0">
      {!ids.length ? (
        <Empty text={t('home.noSpeed')} />
      ) : (
        width > 0 && (
          <>
            <svg
              width={width}
              height={H}
              tabIndex={0}
              role="img"
              aria-label={t('home.speedChart')}
              className="block focus:outline-none focus-visible:ring-2 focus-visible:ring-primary"
              onPointerMove={move}
              onPointerDown={move}
              onPointerLeave={() => setAt(null)}
              onFocus={() => setAt(now)}
              onBlur={() => setAt(null)}
              onKeyDown={key}
            >
              <YAxis ticks={ticks} top={top} width={width} lang={lang} />
              {[10, 5, 0].map((m) => (
                <text key={m} x={x(now - m * 60)} y={H - 6} textAnchor={m === 10 ? 'start' : m ? 'middle' : 'end'} style={AXIS}>
                  {m ? t('home.minAgo', { n: m }) : t('home.now')}
                </text>
              ))}
              {point && <line x1={x(point.t)} x2={x(point.t)} y1={TOP} y2={TOP + PLOT} stroke={AXIS.fill} strokeWidth="1" />}
              {ids.map((id) =>
                parts(id).map((pts, i) =>
                  pts.length === 1 ? (
                    <circle key={`${id}${i}`} cx={pts[0][0]} cy={pts[0][1]} r="4" fill={colorFor(id)} stroke="hsl(var(--card))" strokeWidth="2" />
                  ) : (
                    <polyline
                      key={`${id}${i}`}
                      points={pts.join(' ')}
                      fill="none"
                      stroke={colorFor(id)}
                      strokeWidth="2"
                      strokeLinejoin="round"
                      strokeLinecap="round"
                    />
                  )
                )
              )}
              {point && Object.entries(point.h).map(([id, v]) => (
                <circle key={id} cx={x(point.t)} cy={y(v)} r="4" fill={colorFor(id)} stroke="hsl(var(--card))" strokeWidth="2" />
              ))}
            </svg>
            {point && (
              <Tooltip
                line
                x={x(point.t)}
                width={width}
                title={new Date(point.t * 1000).toLocaleTimeString(locale(lang))}
                rows={ids.filter((id) => id in point.h).map((id) => ({
                  key: id, color: colorFor(id), name: names[id] || id, value: `${num(point.h[id], lang)} ${t('home.tps')}`,
                }))}
              />
            )}
            <Legend ids={ids} names={names} line />
          </>
        )
      )}
    </div>
  );
}

/** Son 14 günün üretilen token'ı: gün başına yığılı sütun. */
export function DailyChart({ days, names }) {
  const { t, lang } = useT();
  const [ref, width] = useWidth();
  const [at, setAt] = useState(null);
  const ids = [...new Set(days.flatMap((d) => Object.keys(d.modeller).filter((id) => d.modeller[id].uretilen)))].sort();
  const totals = days.map((d) => Object.values(d.modeller).reduce((s, m) => s + m.uretilen, 0));
  const { top, ticks } = scale(Math.max(0, ...totals));
  const band = (width - LEFT) / (days.length || 1);
  const bar = Math.max(2, Math.min(24, band - 4));
  const every = Math.ceil(52 / band) || 1; // etiketler üst üste binmesin
  const label = (gun) => {
    const [yy, mm, dd] = gun.split('-').map(Number);
    return new Date(yy, mm - 1, dd).toLocaleDateString(locale(lang), { day: 'numeric', month: 'short' });
  };
  const rows = (d) => [
    ...ids.filter((id) => d.modeller[id]?.uretilen).map((id) => ({
      key: id, color: colorFor(id), name: names[id] || id,
      value: `${d.modeller[id].yaklasik ? '≈ ' : ''}${num(d.modeller[id].uretilen, lang)}`,
    })),
    { key: 'total', name: t('home.total'), value: num(totals[days.indexOf(d)], lang) },
  ];

  if (!ids.length) return <div ref={ref}><Empty text={t('home.noDaily')} /></div>;

  return (
    <div ref={ref} className="relative min-w-0">
      {width > 0 && (
        <>
          <svg width={width} height={H} role="group" aria-label={t('home.dailyChart')} className="block" onPointerLeave={() => setAt(null)}>
            <YAxis ticks={ticks} top={top} width={width} lang={lang} />
            {days.map((d, i) => {
              const x = LEFT + i * band + (band - bar) / 2;
              let base = TOP + PLOT;
              const parts = ids.filter((id) => d.modeller[id]?.uretilen);
              return (
                <g
                  key={d.gun}
                  tabIndex={0}
                  role="img"
                  aria-label={`${label(d.gun)}: ${rows(d).map((r) => `${r.name} ${r.value}`).join(', ')}`}
                  className="focus:outline-none"
                  onPointerEnter={() => setAt(i)}
                  onPointerDown={() => setAt(i)}
                  onFocus={() => setAt(i)}
                  onBlur={() => setAt(null)}
                >
                  <rect x={LEFT + i * band} y={TOP} width={band} height={PLOT} fill={at === i ? 'hsl(var(--secondary))' : 'transparent'} opacity="0.6" />
                  {parts.map((id, n) => {
                    const h = (d.modeller[id].uretilen / top) * PLOT;
                    base -= h;
                    const draw = Math.max(1, h - (n ? 2 : 0)); // dilimler arası 2px boşluk
                    const r = n === parts.length - 1 ? Math.min(4, draw, bar / 2) : 0; // yalnızca üst uç yuvarlak
                    return (
                      <path
                        key={id}
                        fill={colorFor(id)}
                        d={`M${x},${base + draw}V${base + r}q0,${-r} ${r},${-r}H${x + bar - r}q${r},0 ${r},${r}V${base + draw}Z`}
                      />
                    );
                  })}
                  {(days.length - 1 - i) % every === 0 && (
                    <text x={x + bar / 2} y={H - 6} textAnchor={i === days.length - 1 ? 'end' : 'middle'} dx={i === days.length - 1 ? bar / 2 : 0} style={AXIS}>
                      {label(d.gun)}
                    </text>
                  )}
                </g>
              );
            })}
          </svg>
          {at != null && days[at] && (
            <Tooltip x={LEFT + (at + 0.5) * band} width={width} title={label(days[at].gun)} rows={rows(days[at])} />
          )}
          <Legend ids={ids} names={names} />
        </>
      )}
      <details className="mt-2 text-xs">
        <summary className="cursor-pointer text-muted-foreground">{t('home.table')}</summary>
        <div className="mt-2 max-h-64 overflow-auto">
          <table className="w-full text-left tabular-nums">
            <thead className="text-muted-foreground">
              <tr>
                {['day', 'model', 'generated', 'prompt', 'requests'].map((k) => (
                  <th key={k} className="pr-3 font-medium">{t(`home.col.${k}`)}</th>
                ))}
              </tr>
            </thead>
            <tbody>
              {[...days].reverse().flatMap((d) =>
                Object.entries(d.modeller).map(([id, m]) => (
                  <tr key={d.gun + id} className="border-t border-border">
                    <td className="whitespace-nowrap pr-3">{label(d.gun)}</td>
                    <td className="pr-3 [overflow-wrap:anywhere]">{names[id] || id}</td>
                    <td className="pr-3">{m.yaklasik ? '≈ ' : ''}{num(m.uretilen, lang)}</td>
                    <td className="pr-3">{m.yaklasik ? '≈ ' : ''}{num(m.prompt, lang)}</td>
                    <td>≈ {num(m.istek, lang)}</td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </details>
    </div>
  );
}
