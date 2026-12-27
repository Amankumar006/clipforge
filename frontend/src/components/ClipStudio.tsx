import { useEffect, useRef, useState } from 'react';
import { ArrowUpRight, Check, Download, Loader2, Maximize, Pause, Play, Redo2, RotateCcw,
  SkipBack, SkipForward, Stamp, Undo2, Volume2, VolumeX, Youtube } from 'lucide-react';
import type { Clip, YouTubeUploadRecord } from '@/types';
import { captionMotion, clock, colors, exportLength, initialEdit, sampleClip, type Edit, type Track } from '@/studio';
import { useStudio } from '@/hooks/useStudio';
import { useTransport } from '@/hooks/useTransport';
import { Timeline } from './Timeline';
import { LayerPreview } from './LayerPreview';
import { Inspector } from './Inspector';
import { StudioDialog } from './StudioDialog';

interface Props {
  clip: Clip; uploadFor: (item: Clip) => YouTubeUploadRecord | undefined;
  onBrand: (clip: Clip) => void; onSchedule: (clip: Clip) => void;
  onSaved: () => void; onGuard: (blocked: boolean, dirty: boolean) => void;
}

function Workspace({ track, edit, source, change, prepare, scan, notice, insertMedia }: {
  insertMedia: ReturnType<typeof useStudio>['insertMedia'];
  scan: () => void; notice: string;
  track: Track; edit: Edit; source: string; change: (patch: Partial<Edit>) => void; prepare: () => void;
}) {
  const player = useTransport(edit.start, edit.end, source, edit.cuts);
  const [tab, setTab] = useState('Captions');
  const [selected, setSelected] = useState('');
  const select = (id: string) => {
    setTab('Tracks');
    setSelected(id);
    const layer = edit.layers.find(row => row.id === id);
    if (layer) player.seek(layer.start);
  };
  useEffect(() => {
    if (player.video.current) player.video.current.volume = edit.mix.source / 100;
  }, [edit.mix.source, player.video, source]);
  const frame = useRef<HTMLDivElement>(null);
  const cue = edit.cues.find((row) => player.time >= row.start && player.time < row.end);
  return <>
    <div className="monitor">
      <div className="stage">
        <div className="screen" ref={frame}>
          <video {...player.props} onClick={player.toggle} aria-label="Clip preview" />
          {edit.layers.map(layer => <LayerPreview key={layer.id} layer={layer} edit={edit} time={player.time}
            playing={player.playing} muted={player.muted} />)}
          {!player.ready && !player.failed && <span className="opening"><Loader2 className="animate-spin" /> Preparing preview…</span>}
          {player.ready && cue && <div className="subtitle" style={{
            ...captionMotion(edit, cue, player.time),
            bottom: edit.style.bottom + '%', fontSize: (edit.style.size / 12.5) + 'cqw', color: colors[edit.style.color],
          }}>{cue.text}</div>}
          {player.failed && <span className="play-failed">Preview unavailable. Check the video and local API.</span>}
        </div>
      </div>
      <div className="transport">
        <span>{clock(player.time, true)} <small>/ {clock(track.duration)}</small></span>
        <div>
          <button title="Return to start" aria-label="Return to start" onClick={() => player.seek(edit.start)}><SkipBack /></button>
          <button className="play" aria-label={player.playing ? 'Pause' : 'Play'} onClick={player.toggle}>
            {player.playing ? <Pause /> : <Play />}</button>
          <button title="Jump to end" aria-label="Jump to end" onClick={() => player.seek(edit.end)}><SkipForward /></button>
        </div>
        <div>
          <button aria-label={player.muted ? 'Unmute' : 'Mute'} onClick={player.toggleMute}>
            {player.muted ? <VolumeX /> : <Volume2 />}</button>
          {document.fullscreenEnabled && <button aria-label="Fullscreen" onClick={() => {
            void frame.current?.requestFullscreen().catch(() => undefined);
          }}><Maximize /></button>}
        </div>
      </div>
    </div>
    <Timeline edit={edit} selected={selected} select={select} duration={track.duration} src={source}
      time={player.time} seek={player.seek} change={change} />
    <Inspector tab={tab} setTab={setTab} media={{ selected, select, insert: async (file, kind) => {
      player.video.current?.pause();
      const id = await insertMedia(file, kind, player.time);
      if (id) setSelected(id);
    } }} track={track} edit={edit} change={change} time={player.time} seek={player.seek} prepare={prepare}
      scan={() => { player.video.current?.pause(); scan(); }} notice={notice} />
  </>;
}

export function ClipStudio({ clip, onGuard, onSaved, onBrand, onSchedule, uploadFor }: Props) {
  const studio = useStudio(clip, onSaved, onGuard);
  const { edit, track, result, busy, error, issue } = studio;
  const [show, setShow] = useState(false);
  const [showScore, setShowScore] = useState(false);
  const preview = useRef<HTMLElement>(null);
  const output = result ?? (!studio.dirty && clip !== sampleClip ? clip : null);
  const upload = output ? uploadFor(output) : undefined;
  const posting = (upload?.status === 'queued' || upload?.status === 'uploading');
  return <main className="studio-main" ref={preview}>
    <div className="editor-bar">
      <div className="clip-name"><h2 title={clip.title}>{clip.title}</h2>
        <small>{clip === sampleClip ? 'Sample project' : clip.filename} · {studio.dirty ? 'Unsaved edits' : result ? 'Copy saved' : 'Preview'}</small></div>
      {clip.score_parts && <button className="score-btn" aria-label="Explain highlight score"
        onClick={() => setShowScore(true)}>{clip.score}<span>/100</span></button>}
      <div className="history-buttons">
        <button disabled={!studio.canUndo || !!busy} title="Undo" aria-label="Undo" onClick={() => studio.undo()}><Undo2 /></button>
        <button disabled={!studio.canRedo || !!busy} title="Redo" aria-label="Redo" onClick={() => studio.undo(true)}><Redo2 /></button>
        <button disabled={!edit || !track || !!busy} title="Reset edits" aria-label="Reset edits"
          onClick={() => track && studio.change(initialEdit(track))}><RotateCcw /></button>
      </div>
      <button className="cf-btn primary" onClick={() => { preview.current?.querySelector('video')?.pause(); setShow(true); }} disabled={!!busy || (!edit && !output)}>
        {result ? <Check /> : <ArrowUpRight />}{result ? 'Saved copy' : 'Export'}</button>
    </div>
    {(issue || error) && !show && <div className="editor-error" role="alert">{issue || error}
      {!track && <button onClick={studio.retry}>Retry</button>}</div>}
    {track && edit ? <fieldset className="studio-body" disabled={!!busy}>
      <Workspace insertMedia={studio.insertMedia} track={track} edit={edit} source={studio.source} change={studio.change}
        prepare={() => void studio.run('prepare')} scan={() => void studio.run('scan')} notice={studio.notice} />
    </fieldset> : !error && <div className="wait"><Loader2 className="animate-spin" /> Opening clip…</div>}
    {busy && !show && <div className="wait" role="status"><Loader2 className="animate-spin" /> {busy}</div>}
    {showScore && clip.score_parts && <StudioDialog title="Highlight score" close={() => setShowScore(false)}>
      <div className="score-details">
        <strong>{clip.score} / 100</strong>
        <p>{clip.reason}</p>
        {Object.entries(clip.score_parts).map(([label, value]) =>
          <label key={label}>{label}<progress max="25" value={value} /><span>{value} / 25</span></label>)}
        <p>The local ranking uses the original words and timing. It helps compare cuts from this video. It cannot predict views.</p>
      </div>
    </StudioDialog>}
    {show && <StudioDialog title={result ? 'Export ready' : 'Export clip'} close={() => { if (!busy) setShow(false); }}>
      <div className="export-body">
        <h3>{output?.title ?? clip.title}</h3>
        <p>{output ? output.filename : 'New copy · 1080 × 1920 · H.264 MP4'} {edit && ' · ' + clock(exportLength(edit), true)}</p>
        {output ? <>
          {result && <video src={result.file_url} controls playsInline aria-label="Saved export" />}
          <a className="cf-btn primary" href={output.file_url} download={output.filename}><Download /> Download MP4</a>
          <button className="cf-btn" onClick={() => { setShow(false); onBrand(output); }}><Stamp /> Brand a copy</button>
          <button className="cf-btn" disabled={posting} onClick={() => { setShow(false); onSchedule(output); }}>
            <Youtube />{posting ? 'Upload in progress' : 'Schedule on YouTube'}</button>
          {result && <p>Saved in the local library. The source is unchanged.</p>}
        </> : <>
          <p>Render the selected range, visible captions, B-roll and audio mix. You can review, download, brand or schedule the saved copy next.</p>
          <button className="cf-btn primary" disabled={!!busy || !!issue || !edit} onClick={() => void studio.run('save')}>
            {busy ? <Loader2 className="animate-spin" /> : <Download />}{busy || 'Render and save copy'}</button>
        </>}
        {(issue || error) && <p role="alert" className="editor-error">{issue || error}</p>}
      </div>
    </StudioDialog>}
  </main>;
}
