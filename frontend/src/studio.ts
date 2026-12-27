import { sampleVideo } from './api';
import type { Clip } from './types';

export type Cue = { start: number; end: number; text: string };
export type Style = { size: number; bottom: number; color: 'white' | 'gold' | 'mint' };
export type Track = {
  revision: string;
  duration: number;
  clean: boolean;
  needs_preview: boolean;
  flattened: boolean;
  cues: Cue[];
  style: Style;
};
export type Edit = Pick<Track, 'style' | 'clean' | 'revision' | 'cues'> & { start: number; end: number };

export const sampleClip: Clip = {
  title: 'Solar eclipse', start: 0, end: 6, filename: 'eclipse.mp4', job_id: 'sample',
  file_url: sampleVideo, score: 0, reason: 'Original animation · Silent',
};
export const sampleTrack: Track = {
  revision: '', duration: 6, clean: false, needs_preview: false, flattened: false,
  cues: ['The moon crosses.', 'Day turns dark.', 'Light returns slowly.'].map((text, i) =>
    ({ text, start: 2 * i, end: 2 * i + 2 })),
  style: { color: 'white', size: 80, bottom: 19 },
};
export const colors = { white: '#ffffff', gold: '#ffda60', mint: '#86ffc6' };
export const roundTime = (v: number) => Math.round(v * 1000) / 1000;
export const clamp = (v: number, min: number, max: number) => Math.min(max, Math.max(min, v));

export function clock(seconds: number, precise = false) {
  const ticks = Math.max(0, Math.round(seconds * 100));
  const mins = Math.floor(ticks / 6000);
  const secs = String(Math.floor(ticks / 100) % 60).padStart(2, '0');
  return `${String(mins).padStart(2, '0')}:${secs}${precise ? '.' + String(ticks % 100).padStart(2, '0') : ''}`;
}

export function initialEdit(track: Track): Edit {
  const { revision, style, clean, duration, needs_preview, cues } = track;
  return { revision, style, clean, start: 0, end: roundTime(duration), cues: needs_preview ? [] : cues };
}

export function validation(edit: Edit, duration: number) {
  if (edit.start < 0 || edit.end > duration + 0.001 || edit.end - edit.start < 0.5 || edit.end - edit.start > 120)
    return 'Choose a trim range of 0.5 to 120 seconds.';
  let previous = 0;
  for (const [i, cue] of edit.cues.entries()) {
    if (!cue.text.trim()) return `Caption ${i + 1} needs text.`;
    if (cue.start < previous || roundTime(cue.end - cue.start) < 0.01 || cue.end > duration + 0.005)
      return `Check the times on caption ${i + 1}. Captions must stay in order without overlapping.`;
    previous = cue.end;
  }
  return '';
}

// Split an occupied cue at the playhead or fill up to two seconds of free space.
export function insertCue(rows: Cue[], time: number, end: number): Cue[] {
  const at = roundTime(time);
  const index = rows.findIndex((row) => row.end > at);
  const next = rows[index];
  const result = [...rows];
  if (next && next.start <= at) {
    if (at - next.start < 0.05 || next.end - at < 0.05) return rows;
    result.splice(index, 1, { ...next, end: at }, { start: at, end: next.end, text: 'New caption' });
  } else {
    const until = Math.min(roundTime(at + 2), end, next?.start ?? end);
    if (until - at < 0.05) return rows;
    result.splice(index < 0 ? rows.length : index, 0, { start: at, end: until, text: 'New caption' });
  }
  return result;
}
