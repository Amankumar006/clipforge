import { useState } from 'react';
import { colors, motions, type Edit, type Mix, type Style } from '@/studio';

type Preset = { name: string; mix: Mix; style: Style };
const KEY = 'clipforge.studio.presets.v1';

export function preset(name: string, edit: Pick<Edit, 'mix' | 'style'>): Preset {
  const { size, color, bottom, motion = 'still' } = edit.style;
  const { music, source, fade } = edit.mix;
  return { name: name.trim(), style: { size, color, bottom, motion }, mix: { music, source, fade } };
}

function readPresets(): Preset[] {
  try {
    const saved: Preset[] = JSON.parse(localStorage.getItem(KEY) ?? '[]');
    return saved.filter(row => {
      const { mix, style } = row;
      return typeof row.name === 'string' && row.name.length <= 40 && mix && style &&
        [mix.music, mix.source].every(v => Number.isInteger(v) && v >= 0 && v <= 100) &&
        Number.isFinite(mix.fade) && mix.fade >= 0 && mix.fade <= 5 &&
        Object.prototype.hasOwnProperty.call(colors, style.color) && motions.includes(style.motion ?? 'still') &&
        Number.isInteger(style.size) && style.size >= 48 && style.size <= 110 &&
        Number.isInteger(style.bottom) && style.bottom >= 5 && style.bottom <= 75;
    }).map(row => preset(row.name, row));
  } catch { return []; }
}

export function usePresets() {
  const [saved, setSaved] = useState(readPresets);
  const [status, setStatus] = useState('');
  function store(rows: Preset[], message: string) {
    try {
      localStorage.setItem(KEY, JSON.stringify(rows));
      setSaved(rows);
      setStatus(message);
      return true;
    } catch {
      setStatus('Enable browser storage to save presets.');
      return false;
    }
  }
  return { saved, status, save(name: string, edit: Edit) {
    if (saved.some(p => p.name.toLowerCase() === name.trim().toLowerCase())) {
      setStatus('Choose a different preset name.');
      return false;
    }
    return store([preset(name, edit), ...saved], 'Saved on this browser.');
  }, remove: (name: string) => store(saved.filter(p => p.name !== name), 'Preset removed.') };
}
