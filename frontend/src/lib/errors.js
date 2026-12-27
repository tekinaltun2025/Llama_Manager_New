// Yukarı akış hataları ham JSON olarak gelebilir ("... {"error":{"message":"..."}}"): içteki iletiyi göster
export function errorText(x) {
  if (x && typeof x === 'object') return errorText(x.error ?? x.message ?? x.detail ?? JSON.stringify(x));
  const s = String(x);
  const i = s.indexOf('{');
  if (i < 0) return s;
  try {
    const o = JSON.parse(s.slice(i));
    const m = o.error?.message ?? o.error ?? o.message ?? o.detail;
    return typeof m === 'string' ? s.slice(0, i) + m : s;
  } catch {
    return s;
  }
}
