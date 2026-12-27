import { useEffect, useRef, useState } from 'react';
import { mediaUrl } from '@/api';
import { layerVolume, layerWindow, outputTime, type Edit, type Layer } from '@/studio';

type Playback = { edit: Edit; time: number; playing: boolean; muted: boolean };

export function LayerPreview({ layer, edit, time, playing, muted }: Playback & { layer: Layer }) {
  const media = useRef<HTMLVideoElement>(null);
  const [failed, setFailed] = useState(false);
  const { start, end, offset } = layerWindow(edit, layer);
  const elapsed = outputTime(edit, time) - start;
  const active = elapsed >= 0 && elapsed < end - start;
  const video = layer.kind === 'video';
  const volume = video ? 0 : layerVolume(edit.mix, elapsed, end - start);

  useEffect(() => {
    const el = media.current;
    if (!el) return;
    function sync() {
      if (!el) return;
      if (!active) { el.pause(); return; }
      el.volume = volume;
      const at = Math.max(0, offset + elapsed);
      if (!el.seeking && Math.abs(el.currentTime - at) > (playing ? 0.1 : 0.016)) el.currentTime = at;
      if (!playing) el.pause();
      else if (el.paused && !el.ended) void el.play().catch(err => {
        if (err.name !== 'AbortError') setFailed(true);
      });
    }
    if (el.readyState >= 1) sync();
    else el.addEventListener('loadedmetadata', sync);
    return () => el.removeEventListener('loadedmetadata', sync);
  }, [active, elapsed, offset, playing, volume]);

  return <>
    <video aria-hidden="true" ref={media} className={'media-preview ' + layer.layout}
      style={{ visibility: video && active ? 'visible' : 'hidden' }}
      src={mediaUrl(layer)} preload="auto" playsInline muted={video || muted}
      onPlaying={() => setFailed(false)} onError={() => setFailed(true)} />
    {active && failed && <span className="play-failed">Track preview unavailable. Check the file and press play.</span>}
  </>;
}
