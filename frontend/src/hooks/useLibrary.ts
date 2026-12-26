import { useCallback, useRef, useState } from 'react';
import { getLibraryJobs } from '@/api';
import type { LibraryJob } from '@/types';

export function useLibrary() {
  const [libraryJobs, setJobs] = useState<LibraryJob[]>([]);
  const [more, setMore] = useState(false);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const revision = useRef(0);
  const pages = useRef(1);

  const refreshLibrary = useCallback(async (extend = false) => {
    const version = ++revision.current;
    setLoading(true);
    setError('');
    try {
      const count = pages.current + Number(extend);
      const jobs = new Map<string, LibraryJob>();
      let hasMore = false;
      for (let page = 0; page < count; page++) {
        const rows = await getLibraryJobs(page * 20);
        if (version !== revision.current) return [];
        for (const row of rows) jobs.set(row.job_id, row);
        hasMore = rows.length === 20;
        if (!hasMore) break;
      }
      const list = [...jobs.values()];
      pages.current = Math.max(1, Math.ceil(list.length / 20));
      setMore(hasMore);
      setJobs(list);
      return list;
    } catch (err) {
      if (version === revision.current) setError(err instanceof Error ? err.message : 'Saved jobs unavailable');
      return [];
    } finally {
      if (version === revision.current) setLoading(false);
    }
  }, []);

  return { libraryJobs, refreshLibrary, more, loading, error };
}
