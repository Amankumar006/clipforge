import { useState } from 'react';
import { roundTime } from '@/studio';

export function Seconds({ name, value, max, update }: {
  name: string; value: number; max: number; update: (v: number) => void;
}) {
  const [draft, setDraft] = useState<string | null>(null);
  return <input type="number" className="seconds" aria-label={name} min="0" max={max} step="0.01"
    value={draft ?? value} onChange={(e) => setDraft(e.target.value)}
    onKeyDown={(e) => { if (e.key === 'Enter') e.currentTarget.blur(); }}
    onBlur={() => {
      if (draft && Number.isFinite(+draft)) update(roundTime(Math.max(0, Math.min(max, +draft))));
      setDraft(null);
    }} />;
}
