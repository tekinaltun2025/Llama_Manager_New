import { useT } from '@/lib/i18n';
import { THEMES, useTheme } from '@/lib/theme';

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

/** Tasarım seçimi: tıklanınca hemen uygulanır, diğer ayarların kaydedilmemiş hâline dokunmaz. */
export default function ThemePicker() {
  const { t } = useT();
  const { theme, setTheme } = useTheme();
  return (
    <fieldset className="space-y-3">
      <legend className="sr-only">{t('settings.design.title')}</legend>
      <p className="text-sm text-muted-foreground">{t('settings.design.hint')}</p>
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        {THEMES.map((id) => (
          <label
            key={id}
            className={`cursor-pointer space-y-2 rounded-lg border p-2 text-sm hover:bg-secondary has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-primary ${
              theme === id ? 'border-primary ring-1 ring-primary' : ''
            }`}
          >
            <svg data-theme={id} viewBox="0 0 160 90" aria-hidden="true" className="block w-full rounded-md">
              <rect width="160" height="90" fill="hsl(var(--background))" />
              {PREVIEW[id].map(([x, y, w, h, color, r], i) => (
                <rect key={i} x={x} y={y} width={w} height={h} rx={r} fill={`hsl(var(--${color}))`} />
              ))}
            </svg>
            <span className="flex items-center gap-2">
              <input type="radio" name="design" checked={theme === id} onChange={() => setTheme(id)} className="accent-primary" />
              {t(`settings.design.${id}`)}
            </span>
          </label>
        ))}
      </div>
    </fieldset>
  );
}
