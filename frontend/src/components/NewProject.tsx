import { useEffect, useState } from 'react';
import { Cloud, Cpu, FileVideo, Link2, Loader2 } from 'lucide-react';
import { createFileJob, createJob, getProcessing, loopbackApi, type Framing,
  type Processing, type ProcessingStatus } from '@/api';
import { useJobOptions } from '@/hooks/useJobOptions';
import { StudioDialog } from './StudioDialog';

interface Props {
  close: () => void;
  onStarted: (id: string) => void;
  safeToLeave: () => boolean;
}

export function NewProject({ close, onStarted, safeToLeave }: Props) {
  const [url, setUrl] = useState('');
  const [file, setFile] = useState<File | null>(null);
  const [fromFile, setFromFile] = useState(false);
  const [mode, setMode] = useState<Processing>();
  const [status, setStatus] = useState<ProcessingStatus>();
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const { captions, setCaptions, framing, setFraming, names, setNames, corrections, setCorrections, options } = useJobOptions();

  useEffect(() => {
    const controller = new AbortController();
    getProcessing(controller.signal).then((result) => {
      if (!controller.signal.aborted) setStatus(result);
    }).catch((err) => { if (!controller.signal.aborted) setError(err.message); });
    return () => controller.abort();
  }, []);

  const processing = fromFile ? 'local' : mode ?? (status?.local_ready && !status.groq_ready ? 'local' : 'groq');
  const local = processing === 'local';
  const ready = status && (local ? status.local_ready && loopbackApi() : status.groq_ready);
  async function submit() {
    if (!ready || busy || !safeToLeave()) return;
    setError('');
    setBusy(true);
    try {
      const id = fromFile && file ? await createFileJob(file, options())
        : await createJob(url.trim(), options(), processing);
      onStarted(id);
    } catch (exc) {
      setError(exc instanceof Error ? exc.message : 'Could not start this project.');
      setBusy(false);
    }
  }

  return <StudioDialog title="New project" close={() => { if (!busy) close(); }} wide>
    <form onSubmit={(event) => { event.preventDefault(); void submit(); }}>
      <fieldset className="project-fields" disabled={busy}>
        <div className="source-switch">
          <button type="button" aria-pressed={!fromFile} onClick={() => { setFromFile(false); setError(''); }}>
            <Link2 /> Video URL</button>
          <button type="button" aria-pressed={fromFile} onClick={() => { if (fromFile) return; setFromFile(true); setError(''); }}>
            <FileVideo /> Local file</button>
        </div>
        {fromFile ?
          <label className="file-picker">MP4 or MOV · Up to 2 GiB
            <input required type="file" accept=".mp4,.mov,video/mp4,video/quicktime"
              onChange={(e) => setFile(e.target.files?.[0] ?? null)} />
          </label> :
          <input id="video-url" type="url" required aria-label="Source video URL" value={url}
            onChange={(e) => setUrl(e.target.value)} placeholder="https://www.youtube.com/watch?v=…" />}
        <div className="processor">
          <button type="button" aria-pressed={local} onClick={() => setMode('local')}>
            <Cpu /> Local Whisper <small>{status?.model ?? 'CPU'}</small>
          </button>
          <button type="button" disabled={fromFile} aria-pressed={!local} onClick={() => setMode('groq')}>
            <Cloud /> Groq <small>Cloud</small>
          </button>
        </div>
        <p className="processor-note" role="status">
          {!status ? 'Checking processing options…' : local ?
            !loopbackApi() ? 'Use a loopback API address for local processing.' :
            status.message || (fromFile
              ? 'Audio, transcription and highlight scoring stay on this computer. ClipForge saves a local copy of the source.'
              : 'ClipForge downloads the video from its host. Whisper and highlight scoring run locally.')
            : status.groq_ready ? 'Groq receives audio, prompts and transcript text for transcription and ranking.'
              : 'Set GROQ_API_KEY in .env and restart, or choose Local Whisper.'}
        </p>
        <div className="project-options">
          <label>Framing
            <select value={framing ?? ''} onChange={(e) => setFraming(e.target.value as Framing)}>
              {!framing && <option value="">Server default</option>}
              <option value="smart">Smart · Face tracking</option>
              <option value="speaker">Active speaker</option>
              <option value="full">Full picture · Blur</option>
              <option value="center">Center crop</option>
            </select>
          </label>
          <label><input type="checkbox" checked={captions ?? false} onChange={(e) => setCaptions(e.target.checked)} />
            Burn in captions {captions === undefined && '(server default)'}</label>
        </div>
        {framing === 'speaker' && <p className="processor-note">
          For interviews with multiple faces. ClipForge uses mouth movement and audio levels to estimate who is speaking.
          It keeps the current face during quiet passages.
        </p>}
        <details>
          <summary>Names and caption corrections</summary>
          <label>Names, separated by commas<input value={names} onChange={(e) => setNames(e.target.value)} /></label>
          <label>Corrections, one original = replacement per line
            <textarea value={corrections} onChange={(e) => setCorrections(e.target.value)} /></label>
          {!fromFile && <small>ClipForge remembers these entries for this YouTube video.</small>}
        </details>
        {error && <p role="alert" className="text-red-700">{error}</p>}
        <button className="cf-btn primary" disabled={!ready || busy || (fromFile ? !file : !url.trim())}>
          {busy ? <><Loader2 className="animate-spin" /> {fromFile ? 'Importing…' : 'Starting…'}</> : 'Generate clips'}
        </button>
      </fieldset>
    </form>
  </StudioDialog>;
}
