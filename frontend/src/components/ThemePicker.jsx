import { useT } from '@/lib/i18n';
import { METRICS, THEMES, useMetrics, useTheme } from '@/lib/theme';

// Küçük önizleme: [x, y, genişlik, yükseklik, renk, köşe]. Renkler data-theme ile o tasarımın kendisinden gelir.
const NAV_ITEMS = [0, 1, 2, 3, 4];
const PREVIEW = {
  classic: [
    [0, 0, 36, 90, 'card', 0], [36, 0, 124, 14, 'card', 0],
    ...NAV_ITEMS.map((i) => [5, 18 + i * 10, 26, 6, i === 1 ? 'primary' : 'muted', 2]),
    [44, 21, 108, 12, 'secondary', 3], [46, 25, 70, 4, 'primary', 2],
    [44, 38, 52, 20, 'secondary', 3], [100, 38, 52, 20, 'secondary', 3], [44, 62, 52, 20, 'secondary', 3], [100, 62, 52, 20, 'secondary', 3],
  ],
  daylight: [
    [0, 0, 160, 22, 'card', 0], [6, 5, 26, 4, 'foreground', 1],
    ...NAV_ITEMS.map((i) => [6 + i * 22, 14, 16, 3, i === 1 ? 'primary' : 'muted-foreground', 1]), [28, 20, 16, 2, 'primary', 0],
    [8, 28, 144, 10, 'card', 2], [10, 31, 92, 4, 'primary', 1],
    ...NAV_ITEMS.flatMap((i) => [[8, 43 + i * 9, 144, 8, 'card', 1], [12, 46 + i * 9, 34, 2, 'foreground', 1], [58, 46 + i * 9, 44, 2, 'muted-foreground', 1], [132, 45 + i * 9, 16, 4, 'secondary', 1]]),
  ],
  control: [
    [0, 0, 14, 90, 'card', 0],
    ...NAV_ITEMS.map((i) => [4, 6 + i * 11, 6, 6, i === 1 ? 'primary' : 'muted-foreground', 1]),
    [19, 6, 136, 24, 'card', 1], [22, 12, 98, 14, 'primary', 0],
    ...[0, 1, 2].flatMap((c) => [0, 1].map((r) => [19 + c * 46, 35 + r * 26, 44, 23, 'card', 1])),
  ],
  glass: [
    [5, 5, 34, 80, 'card', 7], [44, 5, 111, 12, 'card', 6],
    ...NAV_ITEMS.map((i) => [10, 18 + i * 10, 24, 6, i === 1 ? 'primary' : 'secondary', 3]),
    [44, 22, 111, 15, 'card', 6], [49, 28, 76, 4, 'primary', 2],
    [44, 42, 53, 20, 'secondary', 6], [102, 42, 53, 20, 'card', 6], [44, 66, 53, 19, 'card', 6], [102, 66, 53, 19, 'card', 6],
  ],
};

// Ana sayfa yerleşimlerinin önizlemesi: seçili tasarımın renkleriyle
const CARDS = [6, 57, 108]; // üç eşit kutunun x'i
const METRICS_PREVIEW = {
  gauges: CARDS.flatMap((x) => [[x, 20, 46, 50, 'secondary', 4], [x + 11, 28, 24, 24, 'primary', 12], [x + 17, 34, 12, 12, 'secondary', 6], [x + 9, 59, 28, 4, 'muted-foreground', 2]]),
  memory: [
    [6, 14, 96, 62, 'secondary', 4], [14, 22, 30, 4, 'muted-foreground', 2], [14, 36, 80, 18, 'card', 2], [14, 36, 54, 18, 'primary', 2], [14, 62, 44, 4, 'muted-foreground', 2],
    ...[14, 47].flatMap((y) => [[108, y, 46, 29, 'secondary', 4], [114, y + 17, 34, 5, 'card', 2], [114, y + 17, 20, 5, 'primary', 2]]),
  ],
  history: CARDS.flatMap((x) => [
    [x, 20, 46, 50, 'secondary', 4], [x + 6, 26, 20, 4, 'muted-foreground', 2],
    ...[8, 12, 26, 22, 30].map((h, i) => [x + 6 + i * 7, 64 - h, 5, h, 'primary', 1]),
  ]),
};

// Önizlemeli seçenek kartları
function Options({ name, value, ids, preview, label, onChange, previewTheme, className }) {
  return (
    <div className={`grid gap-3 ${className}`}>
      {ids.map((id) => (
        <label
          key={id}
          className={`cursor-pointer space-y-2 rounded-lg border p-2 text-sm hover:bg-secondary has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-primary ${
            value === id ? 'border-primary ring-1 ring-primary' : ''
          }`}
        >
          <svg data-theme={previewTheme ? id : undefined} viewBox="0 0 160 90" aria-hidden="true" className="block w-full rounded-md">
            <rect width="160" height="90" fill="hsl(var(--background))" />
            {preview[id].map(([x, y, w, h, color, r], i) => (
              <rect key={i} x={x} y={y} width={w} height={h} rx={r} fill={`hsl(var(--${color}))`} />
            ))}
          </svg>
          <span className="flex items-center gap-2">
            <input type="radio" name={name} checked={value === id} onChange={() => onChange(id)} className="accent-primary" />
            {label(id)}
          </span>
        </label>
      ))}
    </div>
  );
}

/** Tasarım ve ana sayfa göstergesi seçimi: tıklanınca hemen uygulanır, diğer ayarların kaydedilmemiş hâline dokunmaz. */
export default function ThemePicker() {
  const { t } = useT();
  const { theme, setTheme } = useTheme();
  const { metrics, setMetrics } = useMetrics();
  return (
    <>
      <fieldset className="space-y-3">
        <legend className="sr-only">{t('settings.design.title')}</legend>
        <p className="text-sm text-muted-foreground">{t('settings.design.hint')}</p>
        <Options
          name="design" value={theme} ids={THEMES} preview={PREVIEW} previewTheme onChange={setTheme}
          label={(id) => t(`settings.design.${id}`)} className="grid-cols-2 lg:grid-cols-4"
        />
      </fieldset>
      <fieldset className="space-y-3">
        <legend className="mb-3 text-sm font-medium">{t('settings.metrics.title')}</legend>
        <Options
          name="metrics" value={metrics} ids={METRICS} preview={METRICS_PREVIEW} onChange={setMetrics}
          label={(id) => t(`settings.metrics.${id}`)} className="grid-cols-2 sm:grid-cols-3"
        />
      </fieldset>
    </>
  );
}
