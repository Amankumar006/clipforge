import { useCallback, useEffect, useMemo, useRef, useState } from 'react';
import { Activity, Clapperboard, Library, Loader2, Plus, Search, X, Youtube } from 'lucide-react';
import type {
  Clip,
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
import { ClipStudio } from '@/components/ClipStudio';
import { StudioDialog } from '@/components/StudioDialog';
import { sampleClip } from '@/studio';
import { ClipCard } from '@/components/ClipCard';
import { YouTubeBar, YouTubeSetupPanel } from '@/components/YouTubeBar';
import { ScheduleModal } from '@/components/ScheduleModal';
import { BrandModal } from '@/components/BrandModal';
import { UploadQueuePanel } from '@/components/UploadQueuePanel';

import { useJobHistory } from '@/hooks/useJobHistory';
import { useJobOptions } from '@/hooks/useJobOptions';
import { useLibrary } from '@/hooks/useLibrary';
import { clipKey, useUploadQueue } from '@/hooks/useUploadQueue';

function formatLibraryLabel(job: LibraryJob): string {
  const date = new Date(job.updated_at);
  const when = Number.isNaN(date.getTime())
    ? ''
    : ` · ${date.toLocaleDateString(undefined, { month: 'short', day: 'numeric' })}`;
  return `${job.job_id} (${job.clips.length})${when}`;
}

function App() {
  const [panel, setPanel] = useState<'new' | 'activity' | 'channels' | null>(null);
  const [selection, setSelection] = useState('');
  const [query, setQuery] = useState('');
  const guard = useRef({ blocked: false, dirty: false });
  const onGuard = useCallback((blocked: boolean, dirty: boolean) => { guard.current = { blocked, dirty }; }, []);
  const safeToLeave = () => !guard.current.blocked && (!guard.current.dirty ||
    window.confirm('Discard unsaved edits and switch clips?'));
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
    void refreshLibrary();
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
    if (!rawUrl.trim() || isSubmitting || !safeToLeave()) return;
    setSubmitError(null);
    setIsSubmitting(true);
    try {
      track(await createJob(rawUrl.trim(), options()));
      setSelectedLibraryId(null);
      setSelection('');
      setQuery('');
      setPanel(null);
      setUrl('');
      setNames('');
      setCorrections('');
    } catch (err) {
      setSubmitError(err instanceof Error ? err.message : 'Could not start the job');
    } finally {
      setIsSubmitting(false);
    }
  }

  const handleConnectYouTube = async (clientKey?: string) => {
    if (!ytStatus?.configured) {
      setPanel('channels');
      setShowYtSetup(true);
      setScheduleClip(null);
      return;
    }
    if (!safeToLeave()) return;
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

  const clips = useMemo(() => {
    if (jobId) return job?.clips ?? [];
    if (selectedLibraryId) return libraryJobs.find((row) => row.job_id === selectedLibraryId)?.clips ?? [];
    return [sampleClip, ...libraryJobs.flatMap((project) => project.clips)];
  }, [job, jobId, libraryJobs, selectedLibraryId]);
  const keyOf = (item: Clip) => clipKey(item.job_id, item.filename);
  const active = clips.find((item) => keyOf(item) === selection) ?? (jobId || selectedLibraryId ? clips[0] : sampleClip);
  const matches = clips.filter((item) => (item.title + ' ' + item.filename).toLowerCase().includes(query.toLowerCase()));
  const pending = uploads.filter((item) => ['uploading', 'queued'].includes(item.status)).length +
    renders.filter((item) => ['rendering', 'queued'].includes(item.status)).length +
    Object.values(jobs).filter((item) => ['processing', 'queued'].includes(item.status)).length;
  const polls = [clipPoll, renderPoll, uploadPoll];
  function project(saved: string | null, recent: string | null = null) {
    if (!safeToLeave()) return;
    setJobId(recent);
    setSelectedLibraryId(saved);
    const first = libraryJobs.find((item) => item.job_id === saved)?.clips[0];
    setSelection(first ? keyOf(first) : '');
    setQuery('');
    setPanel(null);
  }

  return (<>
    <div className="cf-app">
      <header className="cf-top">
        <div className="wordmark"><img src="/clipforge.svg" alt="" width="34" height="34" />
          <h1>ClipForge</h1><span>Studio</span></div>
        <div className="top-actions">
          <button aria-label="Activity" onClick={() => setPanel('activity')}><Activity /><span>Activity</span>
            {pending > 0 && <b>{pending}</b>}</button>
          <button aria-label="YouTube channels" onClick={() => setPanel('channels')}><Youtube />
            <span>Channels{ytStatus?.channels.length ? ' · ' + ytStatus.channels.length : ''}</span></button>
          <button className="cf-btn new" onClick={() => { setSubmitError(null); setPanel('new'); }}><Plus />New project</button>
        </div>
      </header>

      {ytBanner && <div role="status" className="studio-message">{ytBanner.text}
        <button aria-label="Dismiss" onClick={() => setYtBanner(null)}><X /></button></div>}
      <div className="desk">
        <aside className="library">
          <div className="library-head">
            <h2><Library /> Clip library <span>{clips.length}</span></h2>
            <select aria-label="Project" value={jobId ? 'current' : selectedLibraryId ?? ''}
              onChange={(e) => project(e.target.value || null)}>
              <option value="">All projects</option>
              {jobId && <option value="current">Current job · {jobId}</option>}
              {libraryJobs.map((saved) => <option key={saved.job_id} value={saved.job_id}>{formatLibraryLabel(saved)}</option>)}
            </select>
            <label className="find"><Search /><input type="search" aria-label="Search clips"
              value={query} placeholder="Search clips" onChange={(e) => setQuery(e.target.value)} /></label>
          </div>
          <div className="clip-list">
            {matches.map((item) => <ClipCard clip={item} key={keyOf(item)} active={item === active}
              upload={latestUploadByClip.get(keyOf(item))}
              select={() => { if (item !== active && safeToLeave()) setSelection(keyOf(item)); }} />)}
            {!matches.length && <p>{query ? 'No matching clips.' : loading ? 'Reading library…' : 'No clips yet.'}</p>}
            {more && <button className="cf-btn" disabled={loading} onClick={() => void refreshLibrary(true)}>Load older jobs</button>}
          </div>
          <div className="library-foot">
            {active?.reason && <p>{active.reason}</p>}
            {libraryError || polls.some((poll) => poll.lost) ?
              <button onClick={() => { void refreshLibrary(); polls.forEach((poll) => poll.retry()); void refreshYouTube(); }}>
                Connection lost · Retry</button> : <span><i /> {loading ? 'Loading projects…' : 'Local workspace'}</span>}
          </div>
        </aside>

        <div className="work-area">
          {jobId && <div className="job-status" role="status">
            {(!job || ['queued', 'processing'].includes(job.status)) && <Loader2 className="animate-spin" />}
            <span>{job?.stage ?? 'Checking job…'} {job?.error}</span>
            <button onClick={() => project(null)}>All projects</button>
          </div>}
          {active ? <ClipStudio key={keyOf(active)} clip={active} onGuard={onGuard}
            onBrand={setBrandClip} onSchedule={setScheduleClip} uploadFor={(item) => latestUploadByClip.get(keyOf(item))}
            onSaved={() => void refreshLibrary()} />
            : <div className="wait"><Clapperboard />{job?.status === 'failed' ? 'Job failed' :
              job?.status === 'completed' ? 'No clips returned' : jobId ? 'Waiting for the first clip…' : 'No clips available'}
              <button className="cf-btn" onClick={() => project(null)}>Back to library</button></div>}
        </div>
      </div>
    </div>
    {panel === 'new' && <StudioDialog title="New project" close={() => { if (!isSubmitting) setPanel(null); }} wide>
      <p className="mb-4 text-sm text-zinc-600">Paste a video URL you have permission to use. Groq processes the audio and transcript.</p>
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
              aria-label="Source video URL"
              type="url"
              required
              value={url}
              onChange={(e) => setUrl(e.target.value)}
              placeholder="https://www.youtube.com/watch?v=…"
              className="h-11 min-w-0 flex-1 rounded-lg border border-zinc-300 bg-white px-3.5 text-sm text-zinc-900 placeholder-zinc-400 outline-none transition-colors focus:border-zinc-900"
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
            Entries are saved for this YouTube video. These fields clear when the job starts.
          </details>
      {submitError && <p role="alert" className="mt-3 text-sm text-red-700">{submitError}</p>}
    </StudioDialog>}
    {panel === 'channels' && <StudioDialog title="YouTube channels" close={() => setPanel(null)} wide>
      <div className="mb-4 text-sm text-zinc-600">Manage channels here. Choose Export on a clip to schedule it.</div>
          <YouTubeBar
            status={ytStatus}
            connectingKey={ytConnectingKey}
            onToggleSetup={() => setShowYtSetup((v) => !v)}
            onConnect={(clientKey) => void handleConnectYouTube(clientKey)}
            onDisconnect={(id) => void handleDisconnectChannel(id)}
          />
        {ytStatus && !ytStatus.configured && showYtSetup && (
          <YouTubeSetupPanel
            status={ytStatus}
            onRefresh={() => void refreshYouTube()}
            onClose={() => setShowYtSetup(false)}
          />
        )}

    </StudioDialog>}
    {panel === 'activity' && <StudioDialog title="Activity" close={() => setPanel(null)} wide>
      {polls.map(({ lost, retry }, i) => lost && <p className="mb-2 text-sm text-amber-800" key={i}>
        {['Jobs', 'Renders', 'Uploads'][i]} · {lost} <button className="underline" onClick={retry}>Retry</button></p>)}
      <div className="space-y-2 text-sm">
        {!Object.keys(jobs).length && !renders.length && !uploads.length && <p>No recent jobs, renders or uploads.</p>}
        {Object.entries(jobs).reverse().map(([id, row]) =>
          <button className="block w-full rounded-lg bg-zinc-100 p-3 text-left" key={id}
            onClick={() => project(null, id)}>{id} · {row.stage} {row.error}</button>)}
        {[...renders].reverse().map((row) => <p key={row.render_id}>{row.output_filename} · {row.status} {row.error}</p>)}
      </div>
        <UploadQueuePanel
          uploads={uploads}
          onRetry={handleRetryUpload}
          onReschedule={handleRescheduleUpload}
        />

    </StudioDialog>}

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
    </>
  );
}

export default App;
