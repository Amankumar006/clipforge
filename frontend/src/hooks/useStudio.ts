import { useCallback, useEffect, useRef, useState } from 'react';
import { cleanVideo, prepareTrack, readTrack, saveEdit, scanPauses } from '@/api';
import type { Clip } from '@/types';
import { initialEdit, sampleClip, sampleTrack, validation, type Edit, type Track } from '@/studio';
import { useLatestRequest } from './useLatestRequest';

// Mounted with a clip-specific key so requests and undo history cannot cross selections.
export function useStudio(clip: Clip, onSaved: () => void, onGuard: (blocked: boolean, dirty: boolean) => void) {
  const selected = useRef(clip).current;
  const sample = selected === sampleClip;
  const [track, setTrack] = useState<Track | null>(sample ? sampleTrack : null);
  const [edit, setEdit] = useState<Edit | null>(sample ? initialEdit(sampleTrack) : null);
  const [history, setHistory] = useState<Edit[]>([]);
  const [future, setFuture] = useState<Edit[]>([]);
  const [result, setResult] = useState<Clip | null>(null);
  const [busy, setBusy] = useState('');
  const [error, setError] = useState('');
  const [notice, setNotice] = useState('');
  const [retry, setRetry] = useState(0);
  const { begin } = useLatestRequest();
  const lock = useRef(false);

  useEffect(() => {
    if (sample) return;
    const controller = new AbortController();
    setError('');
    readTrack(selected, controller.signal).then((row) => {
      if (controller.signal.aborted) return;
      setTrack(row);
      setEdit(initialEdit(row));
    }).catch((exc) => { if (!controller.signal.aborted) setError(exc.message); });
    return () => controller.abort();
  }, [selected, sample, retry]);

  const dirty = !!track && !!edit && !result && JSON.stringify(edit) !== JSON.stringify(initialEdit(track));
  useEffect(() => {
    onGuard(!!busy, dirty);
    const warn = (e: BeforeUnloadEvent) => { e.preventDefault(); e.returnValue = ''; };
    if (busy || dirty) window.addEventListener('beforeunload', warn);
    return () => { onGuard(false, false); window.removeEventListener('beforeunload', warn); };
  }, [busy, dirty, onGuard]);

  const record = useCallback((patch: Partial<Edit>) => {
    if (!edit) return;
    setNotice('');
    setHistory((rows) => [...rows.slice(-49), edit]);
    setFuture([]);
    setEdit({ ...edit, ...patch });
    setError('');
    setResult(null);
  }, [edit]);

  const change = useCallback((patch: Partial<Edit>) => {
    if (!lock.current) record(patch);
  }, [record]);

  function undo(redo = false) {
    if (!edit || lock.current) return;
    setNotice('');
    const stack = redo ? future : history;
    if (!stack.length) return;
    (redo ? setHistory : setFuture)((rows) => [...rows, edit]);
    (redo ? setFuture : setHistory)(stack.slice(0, -1));
    setEdit(stack[stack.length - 1]);
    setResult(null);
    setError('');
  }

  const issue = track && edit ? validation(edit, track.duration) : '';
  async function run(action: 'prepare' | 'save' | 'scan') {
    if (lock.current || !edit || issue) return;
    lock.current = true;
    const current = begin();
    setNotice('');
    setBusy(action === 'scan' ? 'Checking audio…' : action === 'prepare' ? 'Preparing clean video…' : 'Rendering MP4…');
    setError('');
    try {
      if (action === 'scan') {
        const found = await scanPauses(clip);
        if (!current()) return;
        if (!sample && found.revision !== edit.revision) throw Error('The clip changed. Reopen it to scan.');
        const cuts = found.cuts.filter(cut => cut.start >= edit.start && cut.end <= edit.end);
        if (cuts.length) record({ cuts });
        else setNotice('No internal pauses found in this selection.');
      } else if (action === 'prepare') {
        const row = await prepareTrack(clip);
        if (!current()) return;
        if (row.revision !== edit.revision) throw Error("The video changed. Reopen it before editing.");
        setTrack(row);
        setEdit({ ...initialEdit(row), cuts: edit.cuts, start: edit.start, end: edit.end });
        setHistory([]);
        setFuture([]);
        setResult(null);
      } else {
        const revision = sample ? (await readTrack(clip)).revision : edit.revision;
        const output = await saveEdit(clip, { ...edit, revision });
        onSaved();
        if (current()) setResult(output);
      }
    } catch (exc) {
      if (current()) setError(exc instanceof Error ? exc.message : 'Operation failed');
    } finally {
      lock.current = false;
      if (current()) setBusy('');
    }
  }

  return { track, edit, change, dirty, undo, canUndo: !!history.length, canRedo: !!future.length,
    result, busy, run, issue, error, notice, retry: () => setRetry((n) => n + 1),
    source: track?.clean ? cleanVideo(clip, track.revision) : clip.file_url };
}
