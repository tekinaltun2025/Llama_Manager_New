export async function copyText(text) {
  try {
    await navigator.clipboard.writeText(text);
  } catch {
    // http üzerinden (yerel ağ) clipboard API yok
    const el = document.createElement('textarea');
    el.value = text;
    document.body.appendChild(el);
    el.select();
    document.execCommand('copy');
    el.remove();
  }
}
