const MOBILE_PREVIEW_LIMIT = 40;

export function toLocalInputValue(date: Date): string {
  const pad = (n: number) => n.toString().padStart(2, '0');
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(
    date.getHours(),
  )}:${pad(date.getMinutes())}`;
}

export function nextSlotDate(dayOffset: number, hour: number, minute: number): Date {
  const d = new Date();
  d.setDate(d.getDate() + dayOffset);
  d.setHours(hour, minute, 0, 0);
  if (d.getTime() <= Date.now() + 5 * 60_000) {
    d.setDate(d.getDate() + 1);
  }
  return d;
}

export function mobilePreview(text: string): { text: string; truncated: boolean } {
  const trimmed = text.trim();
  if (Array.from(trimmed).length <= MOBILE_PREVIEW_LIMIT) {
    return { text: trimmed, truncated: false };
  }
  let cut = Array.from(trimmed).slice(0, MOBILE_PREVIEW_LIMIT).join('').trimEnd();
  if (cut.includes(' ') && Array.from(cut).length > MOBILE_PREVIEW_LIMIT - 12) {
    cut = cut.slice(0, cut.lastIndexOf(' ')).trimEnd();
  }
  return { text: `${cut}…`, truncated: true };
}

export function formatWhen(iso: string | null): string {
  if (!iso) return 'Immediate';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
  });
}

export function futureIso(value: string, now = Date.now()): string | null {
  const date = new Date(value);
  if (!(date.getTime() > now) || toLocalInputValue(date) !== value) return null;
  return date.toISOString();
}

export function normalizeTags(raw: string) {
  const seen = new Set<string>();
  return raw.split(',').map((tag) => tag.trim().replace(/^#+/, '').trim().replace(/\s+/g, ' '))
    .filter((tag) => {
      const key = tag.normalize('NFKC').toLowerCase();
      if (!tag || seen.has(key)) return false;
      seen.add(key);
      return true;
    });
}
