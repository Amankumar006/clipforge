import { useState } from 'react';
import { Captions, Palette, Plus, Scissors, Trash2 } from 'lucide-react';
import { clock, colors, exportLength, insertCue, motions, roundTime, type Cue, type Edit, type Track } from '@/studio';

type Props = {
  scan: () => void; notice: string;
  track: Track; edit: Edit; change: (patch: Partial<Edit>) => void;
  time: number; seek: (t: number) => void; prepare: () => void;
};

function Seconds({ name, value, max, update }: {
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

export function Inspector({ track, edit, time, change, seek, prepare, scan, notice }: Props) {
  const [tab, setTab] = useState('Captions');
  const { cues, style } = edit;
  const patch = (index: number, fields: Partial<Cue>) =>
    change({ cues: cues.map((cue, i) => i === index ? { ...cue, ...fields } : cue) });
  const active = cues.find((row) => row.start <= time && row.end > time);
  const added = insertCue(cues, time, edit.end);

  return <aside className="inspector">
    <div className="tool-tabs">{[
      { label: 'Captions', Icon: Captions }, { label: 'Style', Icon: Palette }, { label: 'Trim', Icon: Scissors },
    ].map(({ label, Icon }) => <button key={label} aria-pressed={tab === label}
      onClick={() => setTab(label)}><Icon />{label}</button>)}</div>

    <div className="tools">
      {tab === 'Trim' ? <>
        <h3>Trim clip</h3>
        <p>Drag the violet handles on the timeline or set the cut points in seconds.</p>
        {(['start', 'end'] as const).map((key) =>
          <div key={key} className="field-row">
            <label>{key === 'start' ? 'Start' : 'End'}
              <Seconds name={'Cut ' + key} value={edit[key]} max={track.duration} update={(v) =>
                change(key === 'start' ? { start: Math.min(v, roundTime(edit.end - 0.5)) }
                  : { end: Math.max(v, roundTime(edit.start + 0.5)) })} />
            </label>
            <button className="cf-btn" onClick={() => change({ [key]: roundTime(time) })}
              disabled={key === 'start' ? time > edit.end - 0.5 : time < edit.start + 0.5}>Use playhead</button>
          </div>)}
        <button className="cf-btn" onClick={() => change({ start: 0, end: roundTime(track.duration) })}>Reset trim</button>
        <section className="pause-tool">
          <div className="line-head"><h3>Remove pauses</h3>
            {!!edit.cuts.length && <span>{(edit.end - edit.start - exportLength(edit)).toFixed(2)}s saved</span>}
          </div>
          <p>Skip quiet gaps of at least 0.7 seconds. Playback previews the cuts. The original stays intact.</p>
          {!edit.cuts.length ?
            <button className="cf-btn" onClick={scan}>Find and remove pauses</button> :
            <button className="cf-btn" onClick={() => change({ cuts: [] })}>Restore all pauses</button>}
          {notice && <p role="status">{notice}</p>}
          {edit.cuts.map((cut, i) => <div className="pause-row" key={cut.start}>
            <button className="jump" onClick={() => seek(cut.start - 0.6)}
              disabled={cut.end <= edit.start || cut.start >= edit.end}
              aria-label={'Review pause ' + (i + 1)}>{clock(cut.start, true)} · {(cut.end - cut.start).toFixed(2)}s</button>
            <button aria-label={'Restore pause ' + (i + 1)}
              onClick={() => change({ cuts: edit.cuts.filter((_, index) => index !== i) })}>Restore</button>
          </div>)}
        </section>
      </> : track.needs_preview ? <>
        <h3>Burned captions</h3>
        <p>Rebuild the picture from its source to replace the existing captions. This can take a moment.</p>
        <button className="cf-btn primary" onClick={prepare}>Edit captions</button>
      </> : tab === 'Style' ? <>
        <h3>Caption style</h3>
        <p>Applies to the whole caption track. Final font metrics may vary slightly.</p>
        <div className="swatches">{(Object.keys(colors) as (keyof typeof colors)[]).map((key) =>
          <button key={key} aria-pressed={style.color === key} onClick={() => change({ style: { ...style, color: key } })}>
            <i style={{ background: colors[key] }} />{key}</button>)}</div>
        <h4 className="motion-title">Animation</h4>
        <div className="swatches">{motions.map((motion) =>
          <button key={motion} aria-pressed={(style.motion ?? 'still') === motion}
            onClick={() => change({ style: { ...style, motion } })}>{motion}</button>)}</div>
        <label>Text size <b>{style.size}</b><input type="range" min="48" max="110" value={style.size}
          onChange={(e) => change({ style: { ...style, size: +e.target.value } })} /></label>
        <label>Distance from bottom <b>{style.bottom}%</b><input type="range" min="5" max="75" value={style.bottom}
          onChange={(e) => change({ style: { ...style, bottom: +e.target.value } })} /></label>
        <button className="cf-btn" onClick={() => change({ style: track.style })}>Reset style</button>
      </> : <>
        <div className="line-head"><h3>Caption track</h3><span>{cues.length} lines</span></div>
        {track.flattened && <p>Existing graphics and text are part of this video. New captions appear on top.</p>}
        {!cues.length && <p>Move the playhead to where the first line should begin.</p>}
        {cues.map((cue, i) => <div className={'cue' + (active === cue ? ' selected' : '')} key={i}>
          <div className="cue-head">
            <button className="jump" title="Go to caption" onClick={() => seek(cue.start)}>{clock(cue.start, true)}</button>
            <span>—</span><button className="jump" title="Go to end" onClick={() => seek(cue.end)}>{clock(cue.end, true)}</button>
            <button className="remove" aria-label={'Delete caption ' + (i + 1)}
              onClick={() => change({ cues: cues.filter((_, index) => index !== i) })}><Trash2 /></button>
          </div>
          <textarea aria-label={'Caption ' + (i + 1)} rows={Math.max(1, Math.ceil(cue.text.length / 28))}
            value={cue.text} maxLength={240} onFocus={() => seek(cue.start)}
            onChange={(e) => patch(i, { text: e.target.value })} />
          <details><summary>Timing in seconds</summary>
            <Seconds name={'Caption ' + (i + 1) + ' start'} value={cue.start} max={track.duration}
              update={(start) => patch(i, { start })} /> to <Seconds name={'Caption ' + (i + 1) + ' end'}
              value={cue.end} max={track.duration} update={(end) => patch(i, { end })} />
          </details>
        </div>)}
        <button disabled={added === cues || cues.length >= 500} className="cf-btn add-line"
          onClick={() => change({ cues: added })}><Plus /> {active ? 'Split at playhead' : 'Add caption'}</button>
        {added === cues && <p>Move the playhead between caption boundaries to add a line.</p>}
      </>}
    </div>
  </aside>;
}
