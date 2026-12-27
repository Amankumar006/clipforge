import { useEffect, useRef } from 'react';
import { Captions, Film, Scissors } from 'lucide-react';
import { clock, exportLength, type Edit } from '@/studio';

function Filmstrip({ src, duration }: { src: string; duration: number }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  useEffect(() => {
    const ctx = canvas.current?.getContext('2d');
    if (!ctx) return;
    const probe = document.createElement('video');
    probe.muted = true;
    probe.playsInline = true;
    probe.preload = 'auto';
    let index = 0;
    const frames = 16;
    const capture = () => { probe.currentTime = Math.min(duration, probe.duration) * (index + 0.5) / frames; };
    probe.onloadedmetadata = capture;
    probe.onseeked = () => {
      const w = probe.videoWidth;
      const h = probe.videoHeight;
      const crop = Math.min(h, w);
      ctx.drawImage(probe, (w - crop) / 2, (h - crop) / 2, crop, crop, index * 100, 0, 100, 100);
      if (++index < frames) capture();
    };
    probe.src = src;
    return () => {
      probe.onseeked = probe.onloadedmetadata = null;
      probe.removeAttribute('src');
      probe.load();
    };
  }, [src, duration]);
  return <canvas ref={canvas} width="1600" height="100" aria-hidden="true" />;
}

type Props = {
  edit: Edit; duration: number; src: string; time: number;
  seek: (t: number) => void; change: (patch: Partial<Edit>) => void;
};

export function Timeline({ edit, duration, src, time, seek, change }: Props) {
  const pct = (v: number) => (100 * v / duration) + '%';
  return <section className="timeline" aria-label="Clip timeline">
    <div className="line-head"><h3><Scissors /> Timeline</h3>
      <span>{clock(exportLength(edit), true)} {edit.cuts.length ? 'after cuts' : 'selected'}</span></div>
    <div className="tracks">
      <div className="track-icons"><Film /><Captions /></div>
      <div className="track-body">
        <div className="ruler">{Array.from({ length: 7 }, (_, i) =>
          <span key={i}>{clock(i * duration / 6)}</span>)}</div>
        <div className="strip"><Filmstrip src={src} duration={duration} /></div>
        <div className="cue-track">{edit.cues.map((row, i) =>
          <button type="button" key={i} onClick={() => seek(row.start)}
            className={time >= row.start && time < row.end ? 'current' : ''}
            style={{ left: pct(row.start), width: pct(Math.max(0, row.end - row.start)) }}
            title={row.text}>{row.text}</button>)}</div>
        {edit.cuts.map((cut) => <div key={cut.start} className="pause-mark"
          style={{ left: pct(cut.start), width: pct(cut.end - cut.start) }} />)}
        <div className="shade left" style={{ width: pct(edit.start) }} />
        <div className="shade right" style={{ width: pct(duration - edit.end) }} />
        <input className="scrub" type="range" aria-label="Seek clip" min="0" max={duration} step="0.001"
          value={time} onChange={(e) => seek(+e.target.value)} />
        <div className="needle" style={{ left: pct(time) }} />
        {(['start', 'end'] as const).map((key) =>
          <input className="handle" key={key} type="range" min="0" max={duration} step="0.01"
            value={edit[key]} aria-label={'Trim ' + key} onChange={(e) => {
              const v = +e.target.value;
              if (key === 'start' ? v <= edit.end - 0.5 : v >= edit.start + 0.5) change({ [key]: v });
            }} />)}
      </div>
    </div>
  </section>;
}
