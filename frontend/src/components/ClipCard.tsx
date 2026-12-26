import { CalendarClock, CheckCircle2, Download, ExternalLink, Loader2, AlertCircle, Stamp } from 'lucide-react';
import type { Clip, YouTubeUploadRecord } from '@/types';

function formatTimestamp(seconds: number): string {
  const total = Math.max(0, Math.floor(seconds));
  const h = Math.floor(total / 3600);
  const m = Math.floor((total % 3600) / 60);
  const s = total % 60;
  return h > 0
    ? `${h}:${m.toString().padStart(2, '0')}:${s.toString().padStart(2, '0')}`
    : `${m}:${s.toString().padStart(2, '0')}`;
}

function formatDuration(start: number, end: number): string {
  const secs = Math.max(0, Math.round(end - start));
  const m = Math.floor(secs / 60);
  const s = secs % 60;
  return `${m}:${s.toString().padStart(2, '0')}`;
}

function formatBytes(bytes?: number): string | null {
  if (!bytes || bytes <= 0) return null;
  const mb = bytes / (1024 * 1024);
  return `${mb.toFixed(1)} MB`;
}

function formatShortTime(iso: string): string {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
  });
}

interface ClipCardProps {
  clip: Clip;
  upload?: YouTubeUploadRecord;
  onBrand: (clip: Clip) => void;
  onSchedule: (clip: Clip) => void;
}

export function ClipCard({ clip, upload, onBrand, onSchedule }: ClipCardProps) {
  const hasRange = clip.start !== null && clip.end !== null;
  const durationLabel = hasRange ? formatDuration(clip.start!, clip.end!) : null;
  const sizeLabel = formatBytes(clip.size_bytes);
  const isUploading = upload?.status === 'queued' || upload?.status === 'uploading';
  const isDone = upload?.status === 'completed';
  const isFailed = upload?.status === 'failed';

  return (
    <article className="flex flex-col overflow-hidden rounded-xl border border-zinc-200 bg-white shadow-sm transition-shadow hover:shadow-md">
      {/* Uncropped 9:16 stage on dark backdrop with badges placed at the top so native controls never collide */}
      <div className="relative aspect-[9/16] w-full bg-black">
        <video
          src={`${clip.file_url}#t=0.1`}
          controls
          preload="metadata"
          playsInline
          className="h-full w-full bg-black object-contain"
        />
        {clip.score > 0 && (
          <span className="pointer-events-none absolute left-2.5 top-2.5 rounded-full bg-zinc-900/80 px-2 py-0.5 font-mono text-[11px] font-medium text-amber-300 backdrop-blur-sm">
            {Math.round(clip.score)}/100
          </span>
        )}
        {durationLabel && (
          <span className="pointer-events-none absolute right-2.5 top-2.5 rounded-full bg-black/75 px-2 py-0.5 font-mono text-[11px] text-white backdrop-blur-sm">
            {durationLabel}
          </span>
        )}
      </div>

      <div className="flex flex-1 flex-col gap-3 p-4">
        <div className="space-y-1">
          <h3 className="line-clamp-2 text-sm font-semibold leading-snug text-zinc-900" title={clip.title}>
            {clip.title}
          </h3>
          <div className="flex items-center gap-2 font-mono text-[11px] text-zinc-500">
            {hasRange ? (
              <span>
                {formatTimestamp(clip.start!)} – {formatTimestamp(clip.end!)}
              </span>
            ) : (
              <span className="truncate">{clip.filename}</span>
            )}
            {sizeLabel && <span>· {sizeLabel}</span>}
          </div>
          {clip.reason && (
            <p className="line-clamp-2 text-xs leading-relaxed text-zinc-500" title={clip.reason}>
              {clip.reason}
            </p>
          )}
        </div>

        {upload && (
          <div
            className={`rounded-lg border px-2.5 py-2 text-xs ${
              isDone
                ? 'border-emerald-200 bg-emerald-50 text-emerald-800'
                : isFailed
                  ? 'border-red-200 bg-red-50 text-red-700'
                  : 'border-zinc-200 bg-zinc-50 text-zinc-700'
            }`}
          >
            {isUploading && (
              <div className="space-y-1.5">
                <div className="flex items-center justify-between gap-2">
                  <span className="flex items-center gap-1.5 font-medium">
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    {upload.status === 'queued' ? 'Queued…' : `Uploading ${upload.progress}%`}
                  </span>
                  <span className="truncate text-[11px] text-zinc-500">{upload.channel_title}</span>
                </div>
                <div className="h-1.5 w-full overflow-hidden rounded-full bg-zinc-200">
                  <div
                    className="h-full rounded-full bg-zinc-900 transition-all"
                    style={{ width: `${Math.max(4, upload.progress)}%` }}
                  />
                </div>
              </div>
            )}
            {isDone && (
              <div className="flex items-center justify-between gap-2">
                <span className="flex items-center gap-1.5 font-medium">
                  <CheckCircle2 className="h-3.5 w-3.5 shrink-0" />
                  {upload.publish_at
                    ? `Scheduled ${formatShortTime(upload.publish_at)}`
                    : `Uploaded (${upload.privacy_status})`}
                </span>
                {upload.video_url && (
                  <a
                    href={upload.video_url}
                    target="_blank"
                    rel="noreferrer"
                    className="inline-flex shrink-0 items-center gap-1 font-medium underline underline-offset-2"
                  >
                    View <ExternalLink className="h-3 w-3" />
                  </a>
                )}
              </div>
            )}
            {isFailed && (
              <div className="flex items-start gap-1.5">
                <AlertCircle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                <span className="leading-snug">{upload.error ?? 'Upload failed'}</span>
              </div>
            )}
          </div>
        )}

        <div className="mt-auto space-y-2 pt-1">
          <div className="grid grid-cols-2 gap-2">
            <a
              href={clip.file_url}
              download={clip.filename || undefined}
              className="flex h-9 items-center justify-center gap-1.5 rounded-lg border border-zinc-200 px-3 text-xs font-medium text-zinc-700 transition-colors hover:bg-zinc-50"
            >
              <Download className="h-3.5 w-3.5" />
              Download
            </a>
            <button
              type="button"
              onClick={() => onBrand(clip)}
              className="flex h-9 items-center justify-center gap-1.5 rounded-lg border border-zinc-200 px-3 text-xs font-medium text-zinc-700 transition-colors hover:bg-zinc-50"
            >
              <Stamp className="h-3.5 w-3.5" />
              Brand
            </button>
          </div>
          <button
            type="button"
            disabled={isUploading}
            onClick={() => onSchedule(clip)}
            className="flex h-9 w-full items-center justify-center gap-1.5 rounded-lg bg-red-600 px-3 text-xs font-medium text-white transition-colors hover:bg-red-700 disabled:cursor-not-allowed disabled:opacity-50"
          >
            <CalendarClock className="h-3.5 w-3.5" />
            {isDone ? 'Post again on YouTube' : 'Schedule on YouTube'}
          </button>
        </div>
      </div>
    </article>
  );
}
