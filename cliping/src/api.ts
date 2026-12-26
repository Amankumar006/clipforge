import type {
  BrandingConfig,
  BrandingJobRecord,
  BrandingPreviewResponse,
  BrandingProfile,
  BrandingProfilesResponse,
  ChannelProfilesResponse,
  Clip,
  ClipMetadataRequest,
  ClipMetadataResponse,
  JobState,
  LibraryJob,
  YouTubeChannelScheduleResponse,
  YouTubeStatus,
  YouTubeUploadPatchRequest,
  YouTubeUploadRecord,
  YouTubeUploadRequest,
} from '@/types';

const API_BASE =
  (import.meta.env.VITE_API_BASE as string | undefined)?.replace(/\/$/, '') ||
  'http://localhost:8000';

async function readErrorMessage(res: Response, fallback: string): Promise<string> {
  try {
    const payload = (await res.json()) as { detail?: unknown };
    if (typeof payload.detail === 'string' && payload.detail.trim()) {
      return payload.detail;
    }
  } catch {
    // ignore non-JSON error body
  }
  return `${fallback} (HTTP ${res.status})`;
}

function parseClipLocation(fileUrl: string, fallbackJobId: string): { jobId: string; filename: string } {
  const match = fileUrl.match(/\/files\/([^/]+)\/([^/?#]+)$/);
  if (match) {
    return {
      jobId: decodeURIComponent(match[1]),
      filename: decodeURIComponent(match[2]),
    };
  }
  return { jobId: fallbackJobId, filename: '' };
}

export async function createJob(url: string, captions: boolean): Promise<string> {
  const res = await fetch(`${API_BASE}/jobs`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ url, captions }),
  });
  if (!res.ok) {
    throw new Error(await readErrorMessage(res, 'Failed to create job'));
  }
  const data = (await res.json()) as { job_id?: string };
  if (!data.job_id) {
    throw new Error('Server did not return a job_id');
  }
  return data.job_id;
}

export async function getJob(jobId: string): Promise<JobState> {
  const res = await fetch(`${API_BASE}/jobs/${encodeURIComponent(jobId)}`);
  if (!res.ok) {
    throw new Error(await readErrorMessage(res, 'Failed to fetch job'));
  }
  const data = (await res.json()) as {
    status?: JobState['status'];
    stage?: string;
    error?: string;
    clips?: Array<{
      title?: string;
      start?: number;
      end?: number;
      file_url?: string;
      score?: number;
      reason?: string;
    }>;
  };
  const clips: Clip[] = (data.clips ?? []).map((c) => {
    const fileUrl = c.file_url ?? '';
    const loc = parseClipLocation(fileUrl, jobId);
    return {
      title: c.title ?? 'Untitled clip',
      start: typeof c.start === 'number' ? c.start : null,
      end: typeof c.end === 'number' ? c.end : null,
      file_url: fileUrl,
      job_id: loc.jobId,
      filename: loc.filename,
      score: typeof c.score === 'number' ? c.score : 0,
      reason: c.reason ?? '',
    };
  });
  return {
    status: data.status ?? 'processing',
    stage: data.stage ?? 'Processing',
    clips,
    error: data.error,
  };
}

export async function getLibraryJobs(): Promise<LibraryJob[]> {
  const res = await fetch(`${API_BASE}/library/jobs`);
  if (!res.ok) {
    throw new Error(await readErrorMessage(res, 'Failed to load saved clips'));
  }
  const data = (await res.json()) as Array<{
    job_id: string;
    updated_at: string;
    clips: Array<{
      filename: string;
      title: string;
      start: number | null;
      end: number | null;
      score: number;
      reason: string;
      size_bytes: number;
      file_url: string;
    }>;
  }>;
  return data.map((job) => ({
    job_id: job.job_id,
    updated_at: job.updated_at,
    clips: job.clips.map((c) => ({
      ...c,
      job_id: job.job_id,
    })),
  }));
}

export async function getYouTubeStatus(): Promise<YouTubeStatus> {
  const res = await fetch(`${API_BASE}/youtube/status`);
  if (!res.ok) {
    throw new Error(await readErrorMessage(res, 'Failed to check YouTube status'));
  }
  return (await res.json()) as YouTubeStatus;
}

export async function connectYouTube(clientKey?: string): Promise<string> {
  const res = await fetch(`${API_BASE}/youtube/connect`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(clientKey ? { client_key: clientKey } : {}),
  });
  if (!res.ok) {
    throw new Error(await readErrorMessage(res, 'Failed to start YouTube sign-in'));
  }
  const data = (await res.json()) as { auth_url?: string };
  if (!data.auth_url) {
    throw new Error('Server did not return a Google OAuth URL');
  }
  return data.auth_url;
}

export async function disconnectYouTubeChannel(channelId: string): Promise<void> {
  const res = await fetch(`${API_BASE}/youtube/channels/${encodeURIComponent(channelId)}`, {
    method: 'DELETE',
  });
  if (!res.ok) {
    throw new Error(await readErrorMessage(res, 'Failed to disconnect channel'));
  }
}

export async function startYouTubeUpload(
  payload: YouTubeUploadRequest,
): Promise<YouTubeUploadRecord> {
  const res = await fetch(`${API_BASE}/youtube/upload`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    throw new Error(await readErrorMessage(res, 'Failed to start YouTube upload'));
  }
  return (await res.json()) as YouTubeUploadRecord;
}

export async function getYouTubeUploads(): Promise<YouTubeUploadRecord[]> {
  const res = await fetch(`${API_BASE}/youtube/uploads`);
  if (!res.ok) {
    throw new Error(await readErrorMessage(res, 'Failed to fetch YouTube uploads'));
  }
  return (await res.json()) as YouTubeUploadRecord[];
}

export async function retryYouTubeUpload(
  uploadId: string,
  publishAt?: string | null,
): Promise<YouTubeUploadRecord> {
  const res = await fetch(`${API_BASE}/youtube/uploads/${encodeURIComponent(uploadId)}/retry`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(publishAt ? { publish_at: publishAt } : {}),
  });
  if (!res.ok) {
    throw new Error(await readErrorMessage(res, 'Failed to retry YouTube upload'));
  }
  return (await res.json()) as YouTubeUploadRecord;
}

export async function patchYouTubeUpload(
  uploadId: string,
  patch: YouTubeUploadPatchRequest,
): Promise<YouTubeUploadRecord> {
  const res = await fetch(`${API_BASE}/youtube/uploads/${encodeURIComponent(uploadId)}`, {
    method: 'PATCH',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(patch),
  });
  if (!res.ok) {
    throw new Error(await readErrorMessage(res, 'Failed to update upload'));
  }
  return (await res.json()) as YouTubeUploadRecord;
}

export async function getYouTubeChannelSchedule(
  channelId: string,
  opts?: {
    tzOffsetMinutes?: number;
    maxPerDay?: number;
    minGapHours?: number;
    candidatePublishAt?: string | null;
  },
): Promise<YouTubeChannelScheduleResponse> {
  const params = new URLSearchParams();
  if (typeof opts?.tzOffsetMinutes === 'number') {
    params.set('tz_offset_minutes', String(opts.tzOffsetMinutes));
  }
  if (typeof opts?.maxPerDay === 'number') {
    params.set('max_per_day', String(opts.maxPerDay));
  }
  if (typeof opts?.minGapHours === 'number') {
    params.set('min_gap_hours', String(opts.minGapHours));
  }
  if (opts?.candidatePublishAt) {
    params.set('candidate_publish_at', opts.candidatePublishAt);
  }
  const qs = params.toString();
  const res = await fetch(
    `${API_BASE}/youtube/channels/${encodeURIComponent(channelId)}/scheduled${qs ? `?${qs}` : ''}`,
  );
  if (!res.ok) {
    throw new Error(await readErrorMessage(res, 'Failed to fetch channel schedule'));
  }
  return (await res.json()) as YouTubeChannelScheduleResponse;
}

export async function getMetadataProfiles(): Promise<ChannelProfilesResponse> {
  const res = await fetch(`${API_BASE}/metadata/profiles`);
  if (!res.ok) {
    throw new Error(await readErrorMessage(res, 'Failed to load channel profiles'));
  }
  return (await res.json()) as ChannelProfilesResponse;
}

export async function generateClipMetadata(
  payload: ClipMetadataRequest,
): Promise<ClipMetadataResponse> {
  const res = await fetch(`${API_BASE}/clips/metadata`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(payload),
  });
  if (!res.ok) {
    throw new Error(await readErrorMessage(res, 'Failed to generate Shorts metadata'));
  }
  return (await res.json()) as ClipMetadataResponse;
}

export async function getBrandingProfiles(): Promise<BrandingProfilesResponse> {
  const res = await fetch(`${API_BASE}/branding/profiles`);
  if (!res.ok) {
    throw new Error(await readErrorMessage(res, 'Failed to load branding profiles'));
  }
  return (await res.json()) as BrandingProfilesResponse;
}

export async function saveBrandingProfile(
  key: string,
  config: BrandingConfig,
): Promise<BrandingProfile> {
  const res = await fetch(`${API_BASE}/branding/profiles`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ ...config, key }),
  });
  if (!res.ok) {
    throw new Error(await readErrorMessage(res, 'Failed to save branding profile'));
  }
  return (await res.json()) as BrandingProfile;
}

export async function uploadBrandingLogo(
  logoKey: string,
  dataUrl: string,
): Promise<{ logo_key: string; logo_url: string }> {
  const res = await fetch(`${API_BASE}/branding/logos`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ logo_key: logoKey, data_url: dataUrl }),
  });
  if (!res.ok) {
    throw new Error(await readErrorMessage(res, 'Failed to upload logo'));
  }
  return (await res.json()) as { logo_key: string; logo_url: string };
}

export function brandingLogoUrl(logoKey: string): string {
  return `${API_BASE}/branding/logos/${encodeURIComponent(logoKey)}`;
}

export async function previewBranding(
  jobId: string,
  filename: string,
  config: BrandingConfig,
  previewTimeS: number,
): Promise<BrandingPreviewResponse> {
  const res = await fetch(`${API_BASE}/branding/preview`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({
      job_id: jobId,
      filename,
      config,
      preview_time_s: previewTimeS,
    }),
  });
  if (!res.ok) {
    throw new Error(await readErrorMessage(res, 'Failed to render branding preview'));
  }
  return (await res.json()) as BrandingPreviewResponse;
}

export async function applyBranding(
  jobId: string,
  filename: string,
  config: BrandingConfig,
): Promise<BrandingJobRecord> {
  const res = await fetch(`${API_BASE}/branding/apply`, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ job_id: jobId, filename, config }),
  });
  if (!res.ok) {
    throw new Error(await readErrorMessage(res, 'Failed to start branding render'));
  }
  return (await res.json()) as BrandingJobRecord;
}

export async function getBrandingJob(renderId: string): Promise<BrandingJobRecord> {
  const res = await fetch(`${API_BASE}/branding/jobs/${encodeURIComponent(renderId)}`);
  if (!res.ok) {
    throw new Error(await readErrorMessage(res, 'Failed to fetch branding status'));
  }
  return (await res.json()) as BrandingJobRecord;
}
