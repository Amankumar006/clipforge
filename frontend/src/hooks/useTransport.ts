import { useEffect, useRef, useState } from 'react';
import { clamp } from '@/studio';

export function useTransport(start: number, end: number, src: string) {
  const video = useRef<HTMLVideoElement>(null);
  const [playing, setPlaying] = useState(false);
  const [muted, setMuted] = useState(false);
  const [time, setTime] = useState(start);
  const [ready, setReady] = useState(false);
  const [failed, setFailed] = useState(false);

  function seek(value: number) {
    const t = clamp(value, start, end);
    if (video.current) video.current.currentTime = t;
    setTime(t);
  }

  function toggle() {
    const el = video.current;
    if (!el) return;
    if (!el.paused) return el.pause();
    if (el.currentTime >= end - 0.02 || el.currentTime < start) seek(start);
    void el.play().catch((exc) => { if (exc.name !== 'AbortError') setFailed(true); });
  }

  useEffect(() => {
    setFailed(false);
    setReady(false);
    setPlaying(false);
    setTime(0);
  }, [src]);

  useEffect(() => {
    const el = video.current;
    if (!el) return;
    if (el.currentTime < start || el.currentTime > end) {
      el.currentTime = start;
      setTime(start);
    }
    if (!playing) return;
    let frame: number;
    function tick() {
      if (!el) return;
      if (el.currentTime >= end) {
        el.pause();
        el.currentTime = end;
        setTime(end);
        return;
      }
      setTime(el.currentTime);
      frame = requestAnimationFrame(tick);
    }
    frame = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(frame);
  }, [playing, start, end, src]);

  return { ready, time, seek, toggle, muted, playing, failed, video, toggleMute: () => setMuted(!muted),
    props: {
      src, muted, playsInline: true, ref: video, preload: 'auto',
      onLoadedData: () => setReady(true),
      onPlay: () => setPlaying(true), onError: () => setFailed(true),
      onPause: () => { setPlaying(false); setTime(video.current?.currentTime ?? start); },
      onLoadedMetadata: () => seek(start),
      onEnded: () => { setPlaying(false); setTime(end); },
    },
  };
}
