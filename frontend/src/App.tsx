import { useCallback, useEffect, useMemo, useState } from 'react';
import { Clapperboard, FolderOpen, Loader2, X } from 'lucide-react';
import type {
  Clip,
  JobState,
  LibraryJob,
  YouTubeStatus,
} from '@/types';
import {
  connectYouTube,
  createJob,
  disconnectYouTubeChannel,
  type Framing,
  getYouTubeStatus,
} from '@/api';
import { ClipCard } from '@/components/ClipCard';
import { YouTubeBar, YouTubeSetupPanel } from '@/components/YouTubeBar';
import { ScheduleModal } from '@/components/ScheduleModal';
import { BrandModal } from '@/components/BrandModal';
import { UploadQueuePanel } from '@/components/UploadQueuePanel';

import { useJobHistory } from '@/hooks/useJobHistory';
import { useJobOptions } from '@/hooks/useJobOptions';
import { useLibrary } from '@/hooks/useLibrary';
import { clipKey, useUploadQueue } from '@/hooks/useUploadQueue';

function statusLabel(status: JobState['status']): string {
  switch (status) {
    case 'queued':
      return 'Queued';
    case 'processing':
      return 'Processing';
    case 'completed':
      return 'Completed';
    case 'failed':
      return 'Failed';
  }
}

function formatLibraryLabel(job: LibraryJob): string {
  const date = new Date(job.updated_at);
  const when = Number.isNaN(date.getTime())
    ? ''
    : ` · ${date.toLocaleDateString(undefined, { month: 'short', day: 'numeric' })}`;
  return `${job.job_id} (${job.clips.length})${when}`;
}

function App() {
  const [url, setUrl] = useState('');
  const { captions, setCaptions, framing, setFraming, names, setNames, corrections, setCorrections, options } = useJobOptions();
  const { libraryJobs, refreshLibrary, more, loading, error: libraryError } = useLibrary();
  const { jobs, renders, job, jobId, setJobId, track, trackRender, clipPoll, renderPoll } = useJobHistory(refreshLibrary);
  const [submitError, setSubmitError] = useState<string | null>(null);
  const [isSubmitting, setIsSubmitting] = useState(false);

  const [selectedLibraryId, setSelectedLibraryId] = useState<string | null>(null);

  const [ytStatus, setYtStatus] = useState<YouTubeStatus | null>(null);
  const [ytConnectingKey, setYtConnectingKey] = useState<string | null>(null);
  const [showYtSetup, setShowYtSetup] = useState(false);
  const [ytBanner, setYtBanner] = useState<{ kind: 'success' | 'error'; text: string } | null>(null);
  const { uploads, latestUploadByClip, uploadPoll, handleUploadSubmit, handleRetryUpload, handleRescheduleUpload } =
    useUploadQueue();
  const [scheduleClip, setScheduleClip] = useState<Clip | null>(null);
  const [brandClip, setBrandClip] = useState<Clip | null>(null);

  const refreshYouTube = useCallback(async () => {
    try {
      setYtStatus(await getYouTubeStatus());
    } catch {
      setYtBanner({ kind: 'error', text: 'Could not refresh connected channels.' });
    }
  }, []);

  useEffect(() => {
    void refreshYouTube();
    void refreshLibrary().then((list) => {
      if (list.length > 0) {
        setSelectedLibraryId((prev) => prev ?? list[0].job_id);
      }
    });

    const params = new URLSearchParams(window.location.search);
    const ytParam = params.get('youtube');
    if (ytParam === 'connected') {
      const ch = params.get('channel') ?? 'YouTube channel';
      setYtBanner({ kind: 'success', text: `Connected ${ch}. You can now upload and schedule directly.` });
      window.history.replaceState({}, '', window.location.pathname);
    } else if (ytParam === 'error') {
      setYtBanner({ kind: 'error', text: params.get('message') ?? 'YouTube connection failed.' });
      window.history.replaceState({}, '', window.location.pathname);
    }
  }, [refreshLibrary, refreshYouTube]);

  async function startJob(rawUrl: string) {
    if (!rawUrl.trim() || isSubmitting) return;
    setSubmitError(null);
    setIsSubmitting(true);
    try {
      track(await createJob(rawUrl.trim(), options()));
      setSelectedLibraryId(null);
    } catch (err) {
      setSubmitError(err instanceof Error ? err.message : 'Could not start the job');
    } finally {
      setIsSubmitting(false);
    }
  }

  const handleConnectYouTube = async (clientKey?: string) => {
    if (!ytStatus?.configured) {
      setShowYtSetup(true);
      setScheduleClip(null);
      return;
    }
    setYtConnectingKey(clientKey ?? 'default');
    setYtBanner(null);
    try {
      const authUrl = await connectYouTube(clientKey);
      window.location.href = authUrl;
    } catch (err) {
      setYtBanner({
        kind: 'error',
        text: err instanceof Error ? err.message : 'Could not start YouTube connection.',
      });
      setYtConnectingKey(null);
    }
  };

  const handleDisconnectChannel = async (channelId: string) => {
    try {
      await disconnectYouTubeChannel(channelId);
      setYtBanner({ kind: 'success', text: 'Channel disconnected.' });
      await refreshYouTube();
    } catch (err) {
      setYtBanner({
        kind: 'error',
        text: err instanceof Error ? err.message : 'Failed to disconnect channel.',
      });
    }
  };

  const reset = () => {
    setJobId(null);
    setSubmitError(null);
  };

  const activeLibraryJob = useMemo(
    () => libraryJobs.find((j) => j.job_id === selectedLibraryId) ?? null,
    [libraryJobs, selectedLibraryId],
  );

  const activeStatus = job?.status;
  const isDone = activeStatus === 'completed';
  const isFailed = activeStatus === 'failed' || submitError !== null;
  const errorMessage = submitError ?? job?.error;

  const displayedClips =
    job && job.clips.length > 0 ? job.clips : activeLibraryJob ? activeLibraryJob.clips : [];
  const displayedLabel =
    job && job.clips.length > 0
      ? `Current job · ${jobId}`
      : activeLibraryJob
        ? `Saved clips · ${activeLibraryJob.job_id}`
        : null;

  return (
    <div className="min-h-screen bg-zinc-50 text-zinc-900 antialiased">
      <div className="mx-auto max-w-6xl px-4 py-10 sm:px-6 lg:px-8">
        <header className="mb-8 flex flex-col gap-5 border-b border-zinc-200 pb-6 md:flex-row md:items-start md:justify-between">
          <div>
            <div className="flex items-center gap-2">
              <Clapperboard className="h-5 w-5 text-zinc-900" strokeWidth={1.75} />
              <h1 className="text-xl font-semibold tracking-tight">ClipForge</h1>
            </div>
            <p className="mt-1.5 max-w-lg text-sm leading-relaxed text-zinc-500">
              Generate vertical Shorts from a URL, choose the framing, and schedule straight to YouTube.
            </p>
          </div>
          <YouTubeBar
            status={ytStatus}
            connectingKey={ytConnectingKey}
            onToggleSetup={() => setShowYtSetup((v) => !v)}
            onConnect={(clientKey) => void handleConnectYouTube(clientKey)}
            onDisconnect={(id) => void handleDisconnectChannel(id)}
          />
        </header>

        {ytStatus && !ytStatus.configured && showYtSetup && (
          <YouTubeSetupPanel
            status={ytStatus}
            onRefresh={() => void refreshYouTube()}
            onClose={() => setShowYtSetup(false)}
          />
        )}

        {ytBanner && (
          <div
            className={`mb-6 flex items-center justify-between gap-3 rounded-xl border px-4 py-3 text-sm ${
              ytBanner.kind === 'success'
                ? 'border-emerald-200 bg-emerald-50 text-emerald-800'
                : 'border-red-200 bg-red-50 text-red-700'
            }`}
          >
            <span>{ytBanner.text}</span>
            <button
              type="button"
              onClick={() => setYtBanner(null)}
              className="rounded p-0.5 hover:bg-black/5"
            >
              <X className="h-4 w-4" />
            </button>
          </div>
        )}

        <section className="mb-8 rounded-2xl border border-zinc-200 bg-white p-4 shadow-sm sm:p-5">
          <form
            className="flex flex-col gap-3 sm:flex-row"
            onSubmit={(e) => {
              e.preventDefault();
              void startJob(url);
            }}
          >
            <input
              id="video-url"
              name="video-url"
              type="url"
              required
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              placeholder="https://www.youtube.com/watch?v=…"
              className="h-11 flex-1 rounded-lg border border-zinc-300 bg-white px-3.5 text-sm text-zinc-900 placeholder-zinc-400 outline-none transition-colors focus:border-zinc-900"
            />
            <button
              type="submit"
              disabled={isSubmitting || !url.trim()}
              className="h-11 rounded-lg bg-zinc-900 px-6 text-sm font-medium text-white transition-colors hover:bg-zinc-800 disabled:cursor-not-allowed disabled:opacity-40"
            >
              {isSubmitting ? 'Starting…' : 'Generate clips'}
            </button>
          </form>

          <div className="mt-3 flex flex-wrap items-center justify-between gap-3 text-xs text-zinc-600">
            <label className="inline-flex cursor-pointer items-center gap-2 select-none">
              <input
                id="burn-captions"
                name="burn-captions"
                type="checkbox"
                checked={captions ?? false}
                onChange={(e) => setCaptions(e.target.checked)}
                className="h-3.5 w-3.5 rounded border-zinc-300"
              />
              Burn in captions {captions === undefined && '(server default)'}
            </label>
            <label>Framing
              <select value={framing ?? ''} onChange={(e) => setFraming(e.target.value as Framing)}
                className="ml-2 rounded border p-1">
                {!framing && <option value="">Server default</option>}
                <option value="smart">Smart · face tracking</option>
                <option value="full">Full picture · blurred background</option>
                <option value="center">Center crop</option>
              </select>
            </label>
            {(jobId || submitError) && (
              <button
                type="button"
                onClick={reset}
                className="text-zinc-500 underline-offset-2 transition-colors hover:text-zinc-900 hover:underline"
              >
                New job
              </button>
            )}
          </div>
          <details className="mt-3 text-xs text-zinc-600">
            <summary className="cursor-pointer">Pronunciation and caption glossary</summary>
            <div className="mt-2 grid gap-2 sm:grid-cols-2">
              <label>Names, separated by commas
                <input className="block w-full rounded border p-2" value={names} onChange={(e) => setNames(e.target.value)} />
              </label>
              <label>Corrections, one original = replacement per line
                <textarea className="block w-full rounded border p-2" value={corrections} onChange={(e) => setCorrections(e.target.value)} />
              </label>
            </div>
            Entries are saved for this YouTube video. Clear these fields before starting an unrelated video.
          </details>
        </section>

        {[clipPoll, renderPoll, uploadPoll].map(({ lost, retry }, i) => lost && (
          <p key={i} className="mb-3 text-xs text-amber-800">
            {['Jobs', 'Renders', 'Uploads'][i]} · Connection lost. {lost}
            <button className="ml-2 underline" onClick={retry}>Reconnect</button>
          </p>
        ))}
        {libraryError && <button className="mb-2 text-xs" onClick={() => void refreshLibrary()}>{libraryError} · Retry</button>}
        {(Object.keys(jobs).length > 0 || renders.length > 0) && (
          <details className="mb-4 text-xs text-zinc-600">
            <summary className="cursor-pointer">Recent activity · {Object.keys(jobs).length} jobs · {renders.length} renders</summary>
            <div className="mt-2 grid max-h-48 gap-2 overflow-y-auto">
              {Object.entries(jobs).reverse().map(([id, row]) => (
                <button className="text-left hover:underline" key={id} onClick={() => {
                  setJobId(id); setSelectedLibraryId(null); setSubmitError(null);
                }}>{id} · {row.stage} {row.error}</button>
              ))}
              {[...renders].reverse().map((r) => (
                <span key={r.render_id}>{r.job_id} · {r.output_filename} · {r.status} {r.error}</span>
              ))}
            </div>
          </details>
        )}

        {(jobId || job || submitError) && (
          <section className="mb-8 rounded-xl border border-zinc-200 bg-white px-4 py-3">
            {isFailed ? (
              <p className="text-sm text-red-600">
                <span className="font-medium">{job?.stage ?? 'Request failed'}</span>
                <span className="block">{errorMessage ?? 'The job failed. Check your server and try again.'}</span>
              </p>
            ) : (
              <div className="flex items-center gap-2 text-sm">
                {!isDone && <Loader2 className="h-4 w-4 animate-spin text-zinc-400" />}
                <span className={isDone ? 'font-medium text-zinc-900' : 'text-zinc-600'}>
                  {job?.stage ?? (jobId ? statusLabel(activeStatus ?? 'queued') : '')}
                </span>
                {!isDone && jobId && !clipPoll.lost && <span className="text-xs text-zinc-400">· checking every 3s</span>}
              </div>
            )}
            {!isFailed && isDone && job?.clips.length === 0 && (
              <p className="mt-1 text-sm text-zinc-500">The job finished, but no clips were returned.</p>
            )}
          </section>
        )}

        <UploadQueuePanel
          uploads={uploads}
          onRetry={handleRetryUpload}
          onReschedule={handleRescheduleUpload}
        />

        {libraryJobs.length > 0 && (
          <section className="mb-6 flex flex-wrap items-center gap-2">
            <span className="inline-flex items-center gap-1.5 text-xs font-medium text-zinc-500">
              <FolderOpen className="h-3.5 w-3.5" />
              Saved jobs:
            </span>
            <div className="flex flex-wrap gap-1.5">
              {libraryJobs.map((lj) => {
                const active = !job?.clips.length && selectedLibraryId === lj.job_id;
                return (
                  <button
                    key={lj.job_id}
                    type="button"
                    onClick={() => {
                      setJobId(null);
                      setSubmitError(null);
                      setSelectedLibraryId(lj.job_id);
                    }}
                    className={`rounded-full border px-3 py-1 font-mono text-[11px] transition-colors ${
                      active
                        ? 'border-zinc-900 bg-zinc-900 text-white'
                        : 'border-zinc-200 bg-white text-zinc-600 hover:border-zinc-400 hover:text-zinc-900'
                    }`}
                  >
                    {formatLibraryLabel(lj)}
                  </button>
                );
              })}
              {more && <button className="text-xs underline" disabled={loading}
                onClick={() => void refreshLibrary(true)}>Load older jobs</button>}
            </div>
          </section>
        )}

        {displayedClips.length > 0 ? (
          <section>
            <div className="mb-4 flex items-center justify-between gap-2">
              <h2 className="text-sm font-medium text-zinc-700">
                {displayedClips.length} clip{displayedClips.length === 1 ? '' : 's'}
                {displayedLabel && <span className="ml-2 font-mono text-xs text-zinc-400">{displayedLabel}</span>}
              </h2>
            </div>
            {/* Wider 3-column desktop grid keeps native video controls unclipped and full 9:16 frames sharp */}
            <div className="grid grid-cols-1 gap-5 sm:grid-cols-2 lg:grid-cols-3">
              {displayedClips.map((clip, i) => (
                <ClipCard
                  key={`${clip.job_id}-${clip.filename}-${i}`}
                  clip={clip}
                  upload={latestUploadByClip.get(clipKey(clip.job_id, clip.filename))}
                  onBrand={(selected) => setBrandClip(selected)}
                  onSchedule={(selected) => setScheduleClip(selected)}
                />
              ))}
            </div>
          </section>
        ) : (
          !jobId &&
          !submitError && (
            <div className="rounded-xl border border-dashed border-zinc-300 bg-white px-6 py-10 text-center">
              <p className="text-sm text-zinc-500">Paste a video URL above to generate Shorts.</p>
            </div>
          )
        )}
      </div>

      {scheduleClip && (
        <ScheduleModal
          clip={scheduleClip}
          channels={ytStatus?.channels ?? []}
          onClose={() => setScheduleClip(null)}
          onConnectYouTube={() => void handleConnectYouTube()}
          onSubmit={handleUploadSubmit}
        />
      )}

      {brandClip && (
        <BrandModal
          clip={brandClip}
          onClose={() => setBrandClip(null)}
          onQueued={trackRender}
          onRendered={() => void refreshLibrary()}
        />
      )}
    </div>
  );
}

export default App;
