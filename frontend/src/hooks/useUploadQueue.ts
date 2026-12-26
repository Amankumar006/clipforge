import { useMemo, useRef, useState } from 'react';
import { getYouTubeUploads, patchYouTubeUpload, retryYouTubeUpload, startYouTubeUpload } from '@/api';
import type { YouTubeUploadRecord, YouTubeUploadRequest } from '@/types';
import { usePolling } from './usePolling';

export function clipKey(jobId: string, filename: string): string {
  return `${jobId}/${filename}`;
}

export function useUploadQueue() {
  const [uploads, setUploads] = useState<YouTubeUploadRecord[]>([]);
  const revision = useRef(0);
  const uploadPoll = usePolling('uploads', async (signal) => {
    const version = revision.current;
    const rows = await getYouTubeUploads(signal);
    return { version, rows };
  }, ({ version, rows }) => {
    // An action completed during this request. Discard its outdated snapshot.
    if (version !== revision.current) return true;
    setUploads(rows);
    return rows.some((row) => row.status === 'queued' || row.status === 'uploading');
  }, 1200);

  async function update(action: Promise<YouTubeUploadRecord>) {
    const row = await action;
    revision.current += 1;
    setUploads((prev) => [row, ...prev.filter((u) => u.upload_id !== row.upload_id)]);
    uploadPoll.retry();
  }

  const latestUploadByClip = useMemo(() => {
    const map = new Map<string, YouTubeUploadRecord>();
    for (const u of uploads) {
      const k = clipKey(u.job_id, u.filename);
      if (!map.has(k)) map.set(k, u);
    }
    return map;
  }, [uploads]);

  return {
    uploads, latestUploadByClip, uploadPoll,
    handleUploadSubmit: (payload: YouTubeUploadRequest) => update(startYouTubeUpload(payload)),
    handleRetryUpload: (id: string, time?: string | null) => update(retryYouTubeUpload(id, time)),
    handleRescheduleUpload: (id: string, time: string) => update(patchYouTubeUpload(id, { publish_at: time })),
  };
}
