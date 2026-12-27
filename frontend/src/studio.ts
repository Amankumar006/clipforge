import { sampleVideo } from './api';
import type { Clip } from './types';

export type Cue = { start: number; end: number; text: string };
export type PauseCut = { start: number; end: number };
export const motions = ['still', 'fade', 'pop'] as const;
export type Style = { motion?: typeof motions[number]; size: number; bottom: number; color: 'white' | 'gold' | 'mint' };
export type Track = {
  revision: string;
  duration: number;
  clean: boolean;
  needs_preview: boolean;
  flattened: boolean;
  cues: Cue[];
  style: Style;
};
export type MediaAsset = { id: string; kind: 'video' | 'music'; duration: number };
export type Layer = MediaAsset & {
  name: string; start: number; end: number; offset: number; layout: 'cover' | 'left' | 'right';
};
export type Mix = { source: number; music: number; fade: number };
export const defaultMix: Mix = { source: 100, music: 20, fade: 0.5 };
export type Edit = Pick<Track, 'style' | 'clean' | 'revision' | 'cues'> & { start: number; end: number; cuts: PauseCut[]; layers: Layer[]; mix: Mix };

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
  return { revision, style, clean, cuts: [], layers: [], mix: defaultMix, start: 0, end: roundTime(duration), cues: needs_preview ? [] : cues };
}

export function validation(edit: Edit, duration: number) {
  if (edit.start < 0 || edit.end > duration + 0.001 || edit.end - edit.start < 0.5 || edit.end - edit.start > 120)
    return 'Choose a trim range of 0.5 to 120 seconds.';
  if (exportLength(edit) < 0.5) return 'Keep at least half a second after removing pauses.';
  for (const layer of edit.layers) {
    if (layer.start < 0 || layer.end > duration + 0.005 || roundTime(layer.end - layer.start) < 0.2 ||
        layer.offset < 0 || roundTime(layer.offset + layer.end - layer.start) > layer.duration + 0.005)
      return 'Check timing for ' + layer.name + '. Keep at least 0.2 seconds within the file and clip.';
    if (edit.layers.some(other => other !== layer && other.kind === layer.kind &&
      other.start < layer.end && layer.start < other.end)) return 'Separate items on the same track.';
  }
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

export function outputTime(edit: Edit, at: number) {
  const time = clamp(at, edit.start, edit.end);
  const removed = edit.cuts.reduce((sum, cut) =>
    sum + Math.max(0, Math.min(time, cut.end) - Math.max(edit.start, cut.start)), 0);
  return roundTime(time - edit.start - removed);
}

export const exportLength = (edit: Edit) => outputTime(edit, edit.end);

// Evaluate motion on the output clock. Scrubbing, trimming and skipping a gap
// should show the same animation phase as the encoded caption.
export function captionMotion(edit: Edit, cue: Cue, at: number) {
  const first = outputTime(edit, cue.start);
  const length = outputTime(edit, cue.end) - first;
  const elapsed = outputTime(edit, at) - first;
  if (length < 0.01 || elapsed < 0 || elapsed >= length) return { opacity: 0 };
  if (edit.style.motion === 'fade') {
    const ramp = Math.min(0.14, length / 3);
    return { opacity: Math.min(1, elapsed / ramp, (length - elapsed) / ramp) };
  }
  if (edit.style.motion === 'pop') {
    const peak = Math.min(0.11, length / 3);
    const settle = Math.min(0.19, 2 * length / 3);
    const scale = elapsed < peak ? 0.84 + 0.21 * elapsed / peak :
      1.05 - 0.05 * Math.min(1, (elapsed - peak) / (settle - peak));
    return { transform: 'scale(' + scale + ')', transformOrigin: 'center bottom' };
  }
  return {};
}

export function layerWindow(edit: Edit, layer: Layer) {
  const start = outputTime(edit, layer.start);
  const end = outputTime(edit, layer.end);
  const offset = layer.offset + Math.max(0, edit.start - layer.start);
  return { start, end, offset };
}

export function layerVolume(mix: Mix, elapsed: number, length: number) {
  const fade = Math.min(length / 2, mix.fade);
  return mix.music / 100 * (fade <= 0 ? 1 : clamp(Math.min(elapsed, length - elapsed) / fade, 0, 1));
}

export function addLayer(edit: Edit, asset: MediaAsset, name: string, at: number): Layer {
  const occupied = edit.layers.filter(row => row.kind === asset.kind).sort((a, b) => a.start - b.start);
  let start = roundTime(clamp(at, edit.start, edit.end));
  for (const row of occupied) {
    if (row.start >= start + 0.2) break;
    start = Math.max(start, row.end);
  }
  const next = occupied.find(row => row.start > start);
  const end = roundTime(Math.min(next?.start ?? edit.end, edit.end, start + asset.duration,
    asset.kind === 'video' ? start + 3 : edit.end));
  if (roundTime(end - start) < 0.2) throw Error('Move the playhead to a free space on this track.');
  return { ...asset, name, start, end, offset: 0, layout: 'cover' };
}

export function moveLayer(edit: Edit, row: Layer, target: number, duration: number) {
  const length = row.end - row.start;
  const neighbors = edit.layers.filter(other => other.id !== row.id && other.kind === row.kind);
  const left = Math.max(0, ...neighbors.filter(r => r.end <= row.start).map(r => r.end));
  const right = Math.min(duration, ...neighbors.filter(r => r.start >= row.end).map(r => r.start));
  const start = roundTime(clamp(target, left, right - length));
  return { ...row, start, end: roundTime(start + length) };
}
