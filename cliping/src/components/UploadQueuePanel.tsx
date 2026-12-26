import { useState } from 'react';
import {
  AlertCircle,
  CalendarClock,
  CheckCircle2,
  ChevronDown,
  ChevronUp,
  ExternalLink,
  Loader2,
  RefreshCw,
} from 'lucide-react';
import type { YouTubeUploadRecord } from '@/types';

function toLocalInputValue(iso: string | null): string {
  const base = iso ? new Date(iso) : new Date(Date.now() + 2 * 3600_000);
  const d = Number.isNaN(base.getTime()) ? new Date(Date.now() + 2 * 3600_000) : base;
  const pad = (n: number) => n.toString().padStart(2, '0');
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}T${pad(
    d.getHours(),
  )}:${pad(d.getMinutes())}`;
}

function formatWhen(iso: string | null): string {
  if (!iso) return 'Immediate';
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString(undefined, {
    month: 'short',
    day: 'numeric',
    hour: 'numeric',
    minute: '2-digit',
  });
}

interface UploadQueuePanelProps {
  uploads: YouTubeUploadRecord[];
  onRetry: (uploadId: string, publishAt?: string | null) => Promise<void>;
  onReschedule: (uploadId: string, publishAt: string) => Promise<void>;
}

export function UploadQueuePanel({ uploads, onRetry, onReschedule }: UploadQueuePanelProps) {
  const [expanded, setExpanded] = useState(true);
  const [editingId, setEditingId] = useState<string | null>(null);
  const [editValue, setEditValue] = useState('');
  const [busyId, setBusyId] = useState<string | null>(null);
  const [rowError, setRowError] = useState<Record<string, string>>({});

  if (uploads.length === 0) return null;

  const failedCount = uploads.filter((u) => u.status === 'failed').length;
  const activeCount = uploads.filter((u) => u.status === 'queued' || u.status === 'uploading').length;

  const startEdit = (u: YouTubeUploadRecord) => {
    setEditingId(u.upload_id);
    setEditValue(toLocalInputValue(u.publish_at));
    setRowError((prev) => ({ ...prev, [u.upload_id]: '' }));
  };

  const runAction = async (uploadId: string, fn: () => Promise<void>) => {
    setBusyId(uploadId);
    setRowError((prev) => ({ ...prev, [uploadId]: '' }));
    try {
      await fn();
      setEditingId((cur) => (cur === uploadId ? null : cur));
    } catch (err) {
      setRowError((prev) => ({
        ...prev,
        [uploadId]: err instanceof Error ? err.message : 'Action failed.',
      }));
    } finally {
      setBusyId(null);
    }
  };

  return (
    <section className="mb-6 rounded-xl border border-zinc-200 bg-white shadow-sm">
      <button
        type="button"
        onClick={() => setExpanded((v) => !v)}
        className="flex w-full items-center justify-between gap-3 px-4 py-3 text-left"
      >
        <div className="flex flex-wrap items-center gap-2">
          <CalendarClock className="h-4 w-4 text-zinc-700" />
          <span className="text-xs font-semibold text-zinc-900">
            YouTube upload queue ({uploads.length})
          </span>
          {activeCount > 0 && (
            <span className="inline-flex items-center gap-1 rounded-full bg-zinc-100 px-2 py-0.5 text-[11px] font-medium text-zinc-700">
              <Loader2 className="h-3 w-3 animate-spin" />
              {activeCount} active
            </span>
          )}
          {failedCount > 0 && (
            <span className="rounded-full bg-red-50 px-2 py-0.5 text-[11px] font-medium text-red-700">
              {failedCount} failed
            </span>
          )}
        </div>
        {expanded ? (
          <ChevronUp className="h-4 w-4 text-zinc-400" />
        ) : (
          <ChevronDown className="h-4 w-4 text-zinc-400" />
        )}
      </button>

      {expanded && (
        <div className="divide-y divide-zinc-100 border-t border-zinc-100">
          {uploads.slice(0, 8).map((u) => {
            const isBusy = busyId === u.upload_id;
            const isEditing = editingId === u.upload_id;
            return (
              <div key={u.upload_id} className="space-y-2 px-4 py-3 text-xs">
                <div className="flex flex-wrap items-start justify-between gap-2">
                  <div className="min-w-0 flex-1 space-y-0.5">
                    <div className="flex flex-wrap items-center gap-1.5">
                      {u.status === 'completed' && (
                        <CheckCircle2 className="h-3.5 w-3.5 shrink-0 text-emerald-600" />
                      )}
                      {u.status === 'failed' && (
                        <AlertCircle className="h-3.5 w-3.5 shrink-0 text-red-600" />
                      )}
                      {(u.status === 'queued' || u.status === 'uploading') && (
                        <Loader2 className="h-3.5 w-3.5 shrink-0 animate-spin text-zinc-500" />
                      )}
                      <span className="truncate font-medium text-zinc-900">{u.title}</span>
                      {(u.attempts ?? 1) > 1 && (
                        <span className="rounded bg-zinc-100 px-1.5 py-0.5 font-mono text-[10px] text-zinc-500">
                          ×{u.attempts}
                        </span>
                      )}
                    </div>
                    <p className="text-[11px] text-zinc-500">
                      {u.channel_title || u.channel_id} · {formatWhen(u.publish_at)} ·{' '}
                      <span className="font-mono text-zinc-400">{u.filename}</span>
                      {u.status === 'uploading' && ` · ${u.progress}%`}
                    </p>
                    {u.error && <p className="text-[11px] text-red-600">{u.error}</p>}
                  </div>

                  <div className="flex shrink-0 items-center gap-1.5">
                    {u.video_url && (
                      <a
                        href={u.video_url}
                        target="_blank"
                        rel="noreferrer"
                        className="inline-flex h-7 items-center gap-1 rounded-md border border-zinc-200 px-2.5 text-[11px] font-medium text-zinc-700 hover:bg-zinc-50"
                      >
                        Open
                        <ExternalLink className="h-3 w-3" />
                      </a>
                    )}
                    {u.status === 'failed' && (
                      <>
                        <button
                          type="button"
                          disabled={isBusy}
                          onClick={() => (isEditing ? setEditingId(null) : startEdit(u))}
                          className="inline-flex h-7 items-center rounded-md border border-zinc-200 px-2.5 text-[11px] font-medium text-zinc-700 hover:bg-zinc-50 disabled:opacity-50"
                        >
                          {isEditing ? 'Cancel' : 'Reschedule'}
                        </button>
                        <button
                          type="button"
                          disabled={isBusy}
                          onClick={() => void runAction(u.upload_id, () => onRetry(u.upload_id))}
                          className="inline-flex h-7 items-center gap-1 rounded-md bg-zinc-900 px-2.5 text-[11px] font-medium text-white hover:bg-zinc-800 disabled:opacity-50"
                        >
                          {isBusy ? (
                            <Loader2 className="h-3 w-3 animate-spin" />
                          ) : (
                            <RefreshCw className="h-3 w-3" />
                          )}
                          Retry
                        </button>
                      </>
                    )}
                  </div>
                </div>

                {isEditing && (
                  <div className="flex flex-wrap items-center gap-2 rounded-lg border border-zinc-200 bg-zinc-50 p-2.5">
                    <input
                      type="datetime-local"
                      value={editValue}
                      onChange={(e) => setEditValue(e.target.value)}
                      className="h-8 rounded-md border border-zinc-300 bg-white px-2 text-xs outline-none focus:border-zinc-900"
                    />
                    <button
                      type="button"
                      disabled={isBusy}
                      onClick={() => {
                        const parsed = new Date(editValue);
                        if (Number.isNaN(parsed.getTime()) || parsed.getTime() <= Date.now()) {
                          setRowError((prev) => ({
                            ...prev,
                            [u.upload_id]: 'Pick a future date and time.',
                          }));
                          return;
                        }
                        void runAction(u.upload_id, () =>
                          onReschedule(u.upload_id, parsed.toISOString()),
                        );
                      }}
                      className="h-8 rounded-md border border-zinc-300 bg-white px-3 text-[11px] font-medium text-zinc-800 hover:bg-zinc-100 disabled:opacity-50"
                    >
                      Save time
                    </button>
                    <button
                      type="button"
                      disabled={isBusy}
                      onClick={() => {
                        const parsed = new Date(editValue);
                        if (Number.isNaN(parsed.getTime()) || parsed.getTime() <= Date.now()) {
                          setRowError((prev) => ({
                            ...prev,
                            [u.upload_id]: 'Pick a future date and time.',
                          }));
                          return;
                        }
                        void runAction(u.upload_id, () =>
                          onRetry(u.upload_id, parsed.toISOString()),
                        );
                      }}
                      className="h-8 rounded-md bg-red-600 px-3 text-[11px] font-medium text-white hover:bg-red-700 disabled:opacity-50"
                    >
                      Save &amp; retry
                    </button>
                  </div>
                )}

                {rowError[u.upload_id] && (
                  <p className="text-[11px] text-red-600">{rowError[u.upload_id]}</p>
                )}
              </div>
            );
          })}
        </div>
      )}
    </section>
  );
}
