import { useState } from 'react';
import { getBrandingJobs, getJobs } from '@/api';
import type { BrandingJobRecord, JobState } from '@/types';
import { usePolling } from './usePolling';

export function useJobHistory(refreshLibrary: () => void) {
  const [jobs, setJobs] = useState<Record<string, JobState>>({});
  const [renders, setRenders] = useState<BrandingJobRecord[]>([]);
  const [jobId, setJobId] = useState<string | null>(null);
  const [started, setStarted] = useState('');
  const [renderId, setRenderId] = useState('');
  const clipPoll = usePolling('clips:' + started, getJobs, (next) => {
    if (Object.keys(next).some((key) => jobs[key] && next[key].clips.length !== jobs[key].clips.length)) {
      refreshLibrary();
    }
    setJobs(next);
    return Object.values(next).some((row) => ['processing', 'queued'].includes(row.status));
  });
  const renderPoll = usePolling('renders:' + renderId, getBrandingJobs, (next) => {
    if (next.some((row) => row.status === 'completed' && (row.render_id === renderId || renders.length > 0)
        && !renders.some((prev) => prev.render_id === row.render_id && prev.status === 'completed'))) {
      refreshLibrary();
    }
    setRenders(next);
    return next.some((row) => ['queued', 'rendering'].includes(row.status));
  });
  const track = (id: string) => {
    setJobs((prev) => ({ ...prev, [id]: { status: 'queued', stage: 'Queued', clips: [] } }));
    setJobId(id);
    setStarted(id);
  };
  return {
    jobs, renders, jobId, setJobId, track, trackRender: setRenderId, clipPoll, renderPoll,
    job: jobId ? jobs[jobId] : undefined,
  };
}
