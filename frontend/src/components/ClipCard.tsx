import { Check, Film } from 'lucide-react';
import { clock, sampleClip } from '@/studio';
import type { Clip, YouTubeUploadRecord } from '@/types';

export function ClipCard({ clip, active, select, upload }: {
  clip: Clip; active: boolean; select: () => void; upload?: YouTubeUploadRecord;
}) {
  const duration = clip.start !== null && clip.end !== null ? clock(clip.end - clip.start) : '';
  return <button className="clip-option" aria-pressed={active} onClick={select}>
    <span className="thumb"><Film /><video src={clip.file_url + '#t=0.4'} muted playsInline preload="metadata" /></span>
    <span className="clip-info"><strong>{clip.title}</strong>
      <small>{[duration, clip === sampleClip ? 'Sample' : clip.score > 0 ? Math.round(clip.score) + '/100'
        : clip.size_bytes ? (clip.size_bytes / 1048576).toFixed(1) + ' MB' : clip.filename].filter(Boolean).join(' · ')}</small>
      {upload && <small>YouTube · {upload.status}</small>}</span>
    {active && <Check />}
  </button>;
}
