import { useRef, useState } from 'react';
import { Film, Music2, Trash2 } from 'lucide-react';
import { usePresets } from '@/hooks/usePresets';
import { clock, defaultMix, roundTime, type Edit, type Layer, type MediaAsset } from '@/studio';
import { Seconds } from './Seconds';

export type MediaControls = {
  selected: string;
  select: (id: string) => void;
  insert: (file: File, kind: MediaAsset['kind']) => void;
};
type Props = {
  edit: Edit; duration: number; change: (patch: Partial<Edit>) => void;
  media: MediaControls; needsPreview: boolean; prepare: () => void;
};

function SettingsPresets({ edit, change }: Pick<Props, 'edit' | 'change'>) {
  const presets = usePresets();
  const [name, setName] = useState('');
  return <section className="track-section">
    <h3>Presets</h3>
    <p>Reuse your caption style, audio levels and fades in this browser.</p>
    <div className="preset-input">
      <input placeholder="Preset name" maxLength={40} aria-label="Preset name" value={name}
        onChange={event => setName(event.target.value)} />
      <button className="cf-btn" disabled={!name.trim()} onClick={() => {
        if (presets.save(name, edit)) setName('');
      }}>Save preset</button>
    </div>
    {presets.status && <small role="status">{presets.status}</small>}
    {presets.saved.map(row => <div className="preset-row" key={row.name}>
      <button className="jump" aria-label={'Apply preset ' + row.name}
        onClick={() => change({ style: row.style, mix: row.mix })}>{row.name}</button>
      <button aria-label={'Delete preset ' + row.name} className="remove"
        onClick={() => presets.remove(row.name)}><Trash2 /></button>
    </div>)}
  </section>;
}

function ImportButton({ kind, media, disabled }: { kind: Layer['kind']; media: MediaControls; disabled: boolean }) {
  const input = useRef<HTMLInputElement>(null);
  const video = kind === 'video';
  return <>
    <button className="cf-btn" disabled={disabled} onClick={() => input.current?.click()}>
      {video ? <Film /> : <Music2 />}{video ? 'Add B-roll' : 'Add music'}</button>
    <input type="file" ref={input} hidden aria-label={video ? 'Choose B-roll' : 'Choose music'}
      accept={video ? '.mp4,.mov' : '.mp3,.wav,.m4a'} onChange={event => {
        const file = event.target.files?.[0];
        event.target.value = '';
        if (file) media.insert(file, kind);
      }} />
  </>;
}

export function MediaTools({ edit, duration, change, media, needsPreview, prepare }: Props) {
  const { layers, mix } = edit;
  const selected = layers.find(row => row.id === media.selected) ?? layers[0];
  function patch(fields: Partial<Layer>) {
    change({ layers: layers.map(row => row === selected ? { ...row, ...fields } : row) });
  }
  return <div className="media-tools">
    <div className="line-head"><h3>Media tracks</h3><span>{layers.length} / 8</span></div>
    {needsPreview && <div className="track-note">
      <p>Prepare the captions first so they stay visible over B-roll.</p>
      <button className="cf-btn primary" onClick={prepare}>Edit captions</button>
    </div>}
    <div className="imports">
      <ImportButton media={media} disabled={needsPreview || layers.length >= 8} kind="video" />
      <ImportButton media={media} disabled={layers.length >= 8} kind="music" />
    </div>
    <p>Insert at the playhead. Video plays muted. ClipForge caches up to two minutes per file locally. Limit 256 MiB.</p>
    {selected && <section className="layer-card">
      <select aria-label="Selected track item" value={selected.id} onChange={e => media.select(e.target.value)}>
        {layers.map(row => <option key={row.id} value={row.id}>{clock(row.start, true)} · {row.name}</option>)}
      </select>
      <div className="layer-times">
        <label>Start<Seconds name="Layer start" value={selected.start} max={duration} update={start => patch({ start })} /></label>
        <label>End<Seconds name="Layer end" value={selected.end} max={duration} update={end => patch({ end })} /></label>
        <label>File in<Seconds name="Source offset" value={selected.offset} max={selected.duration}
          update={offset => patch({ offset })} /></label>
      </div>
      {selected.kind === 'video' && <select aria-label="B-roll layout" value={selected.layout}
        onChange={e => patch({ layout: e.target.value as Layer['layout'] })}>
        <option value="cover">Full frame</option><option value="left">Inset · Top left</option>
        <option value="right">Inset · Top right</option>
      </select>}
      <div className="layer-foot"><small>{roundTime(selected.duration)}s source</small>
        <button onClick={() => change({ layers: layers.filter(row => row !== selected) })}>Remove item</button></div>
    </section>}
    <section className="track-section">
      <div className="line-head"><h3>Audio mix</h3>
        <button className="jump" onClick={() => change({ mix: defaultMix })}>Reset mix</button></div>
      {(['source', 'music', 'fade'] as const).map(key => <label key={key}>
        {{ source: 'Original audio', music: 'Music volume', fade: 'Music fade in and out' }[key]}
        <b>{mix[key]}{key === 'fade' ? ' s' : '%'}</b>
        <input type="range" min="0" max={key === 'fade' ? 5 : 100} step={key === 'fade' ? 0.1 : 1}
          value={mix[key]} onChange={e => change({ mix: { ...mix, [key]: +e.target.value } })} />
      </label>)}
    </section>
    <SettingsPresets edit={edit} change={change} />
  </div>;
}
