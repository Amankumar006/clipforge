import type { Edit, MediaAsset, Track } from './studio';
import type {
  BrandingConfig,
  Clip,
  BrandingJobRecord,
  BrandingPreviewResponse,
  BrandingProfile,
  BrandingProfilesResponse,
  ChannelProfilesResponse,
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

export class ApiError extends Error {
  constructor(message: string, public readonly status: number) {
    super(message);
  }
}

interface Options {
  method?: 'DELETE' | 'POST' | 'PATCH';
  body?: unknown;
  signal?: AbortSignal;
}

async function request<T>(path: string, fallback: string, options: Options = {}): Promise<T> {
  const { method, body, signal } = options;
  const res = await fetch(API_BASE + path, {
    method, signal,
    ...(body === undefined ? {} : {
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
    }),
  });
  if (!res.ok) throw new ApiError(await readErrorMessage(res, fallback), res.status);
  if (method === 'DELETE' || res.status === 204) return undefined as T;
  return res.json();
}

export type Framing = 'center' | 'smart' | 'speaker' | 'full';
export interface JobOptions {
  captions?: boolean;
  framing?: Framing;
  prompt_names?: string[];
  caption_corrections?: Record<string, string>;
}

export type Processing = 'local' | 'groq';
export interface ProcessingStatus {
  local_ready: boolean;
  groq_ready: boolean;
  model: string;
  message: string;
}

export const getProcessing = (signal: AbortSignal) =>
  request<ProcessingStatus>('/processing', 'Could not check processing options', { signal });

export function loopbackApi() {
  const endpoint = new URL(API_BASE, window.location.href);
  return ['localhost', '127.0.0.1', '[::1]'].includes(endpoint.hostname);
}

export async function createFileJob(file: File, options: JobOptions): Promise<string> {
  if (!loopbackApi()) throw Error('Local videos require a loopback API address.');
  if (!file.size || file.size > 2 * 1024 ** 3) throw Error('Choose a video up to 2 GiB.');
  const encoded = encodeURIComponent(JSON.stringify(options));
  if (encoded.length > 8192) throw Error('Shorten the caption glossary.');
  const res = await fetch(API_BASE + '/jobs/file', {
    method: 'POST', body: file, redirect: 'error',
    headers: { 'Content-Type': 'application/octet-stream', 'X-ClipForge-Options': encoded },
  });
  if (!res.ok) throw new ApiError(await readErrorMessage(res, 'Could not import video'), res.status);
  const { job_id } = await res.json();
  if (!job_id) throw Error('Server did not return a job ID');
  return job_id;
}

export async function createJob(url: string, options: JobOptions, processing: Processing = 'groq'): Promise<string> {
  const data = await request<{ job_id: string }>('/jobs', 'Failed to create job', {
    method: 'POST', body: { url, ...options, processing },
  });
  if (!data.job_id) throw new Error('Server did not return a job_id');
  return data.job_id;
}

export const getJobDefaults = () => request<{ captions: boolean; framing: Framing }>(
  '/jobs/defaults/config', 'Could not read job defaults',
);

type ServerJob = Omit<JobState, 'error'> & { error: string | null };
const normalizeJob = (row: ServerJob): JobState => ({ ...row, error: row.error ?? undefined });

export async function getJob(jobId: string, signal?: AbortSignal): Promise<JobState> {
  return normalizeJob(await request<ServerJob>(`/jobs/${encodeURIComponent(jobId)}`, 'Failed to fetch job', { signal }));
}

export async function getJobs(signal: AbortSignal) {
  const rows = await request<Record<string, ServerJob>>('/jobs', 'Failed to load jobs', { signal });
  return Object.fromEntries(Object.entries(rows).map(([id, job]) => [id, normalizeJob(job)]));
}

export const getBrandingJobs = (signal: AbortSignal) =>
  request<BrandingJobRecord[]>('/branding/jobs', 'Failed to load renders', { signal });

export async function getLibraryJobs(offset = 0): Promise<LibraryJob[]> {
  const data = await request<LibraryJob[]>(`/library/jobs?offset=${offset}`, 'Failed to load saved clips');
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
  return request('/youtube/status', 'Failed to check YouTube status');
}

export async function connectYouTube(clientKey?: string): Promise<string> {
  const data = await request<{ auth_url?: string }>(`/youtube/connect`, 'Failed to start YouTube sign-in', {
    method: 'POST',
    body: clientKey ? { client_key: clientKey } : {},
  });
  if (!data.auth_url) {
    throw new Error('Server did not return a Google OAuth URL');
  }
  return data.auth_url;
}

export async function disconnectYouTubeChannel(channelId: string): Promise<void> {
  return request(`/youtube/channels/${encodeURIComponent(channelId)}`, 'Failed to disconnect channel', {
    method: 'DELETE',
  });
}

export async function startYouTubeUpload(
  payload: YouTubeUploadRequest,
): Promise<YouTubeUploadRecord> {
  return request('/youtube/upload', 'Failed to start YouTube upload', {
    method: 'POST',
    body: payload,
  });
}

export async function getYouTubeUploads(signal?: AbortSignal): Promise<YouTubeUploadRecord[]> {
  return request('/youtube/uploads', 'Failed to fetch YouTube uploads', { signal });
}

export async function retryYouTubeUpload(
  uploadId: string,
  publishAt?: string | null,
): Promise<YouTubeUploadRecord> {
  return request(`/youtube/uploads/${encodeURIComponent(uploadId)}/retry`, 'Failed to retry YouTube upload', {
    method: 'POST',
    body: publishAt ? { publish_at: publishAt } : {},
  });
}

export async function patchYouTubeUpload(
  uploadId: string,
  patch: YouTubeUploadPatchRequest,
): Promise<YouTubeUploadRecord> {
  return request(`/youtube/uploads/${encodeURIComponent(uploadId)}`, 'Failed to update upload', {
    method: 'PATCH',
    body: patch,
  });
}

export async function getYouTubeChannelSchedule(
  channelId: string,
  opts?: {
    signal?: AbortSignal;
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
  return request(`/youtube/channels/${encodeURIComponent(channelId)}/scheduled${qs ? `?${qs}` : ''}`, 'Failed to fetch channel schedule', { signal: opts?.signal });
}

export async function getMetadataProfiles(): Promise<ChannelProfilesResponse> {
  return request('/metadata/profiles', 'Failed to load channel profiles');
}

export async function generateClipMetadata(
  payload: ClipMetadataRequest,
): Promise<ClipMetadataResponse> {
  return request('/clips/metadata', 'Failed to generate Shorts metadata', {
    method: 'POST',
    body: payload,
  });
}

export async function getBrandingProfiles(): Promise<BrandingProfilesResponse> {
  return request('/branding/profiles', 'Failed to load branding profiles');
}

export async function saveBrandingProfile(
  key: string,
  config: BrandingConfig,
): Promise<BrandingProfile> {
  return request('/branding/profiles', 'Failed to save branding profile', {
    method: 'POST',
    body: { ...config, key },
  });
}

export async function uploadBrandingLogo(
  logoKey: string,
  dataUrl: string,
): Promise<{ logo_key: string; logo_url: string }> {
  return request('/branding/logos', 'Failed to upload logo', {
    method: 'POST',
    body: { logo_key: logoKey, data_url: dataUrl },
  });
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
  return request('/branding/preview', 'Failed to render branding preview', {
    method: 'POST',
    body: {
      job_id: jobId,
      filename,
      config,
      preview_time_s: previewTimeS,
    },
  });
}

export async function applyBranding(
  jobId: string,
  filename: string,
  config: BrandingConfig,
): Promise<BrandingJobRecord> {
  return request('/branding/apply', 'Failed to start branding render', {
    method: 'POST',
    body: { job_id: jobId, filename, config },
  });
}

export async function getBrandingJob(renderId: string, signal?: AbortSignal): Promise<BrandingJobRecord> {
  return request(`/branding/jobs/${encodeURIComponent(renderId)}`, 'Failed to fetch branding status', { signal });
}

export const sampleVideo = API_BASE + '/studio/sample/video.mp4';

const studioPath = (clip: Clip) =>
  `/studio/${encodeURIComponent(clip.job_id)}/${encodeURIComponent(clip.filename)}`;

export const readTrack = (clip: Clip, signal?: AbortSignal) =>
  request<Track>(studioPath(clip), 'Could not open this clip', { signal });

export const prepareTrack = (clip: Clip) =>
  request<Track>(studioPath(clip) + '/preview', 'Could not prepare the caption track', { method: 'POST' });

export const cleanVideo = (clip: Clip, revision: string) =>
  API_BASE + studioPath(clip) + '/preview?revision=' + encodeURIComponent(revision);

export const saveEdit = (clip: Clip, body: Edit) => {
  const layers = body.layers.map(({ id, kind, start, end, offset, layout }) =>
    ({ id, kind, start, end, offset, layout }));
  return request<Clip>(studioPath(clip) + '/export', 'Could not export this cut',
    { method: 'POST', body: { ...body, layers } });
};

export const mediaUrl = ({ id, kind }: MediaAsset) => API_BASE + '/studio/media/' + kind + '/' + id;

export async function importMedia(file: File, kind: MediaAsset['kind']): Promise<MediaAsset> {
  if (!loopbackApi()) throw Error('Import tracks using a loopback API address.');
  if (!file.size || file.size > 256 * 1024 ** 2) throw Error('Choose a file up to 256 MiB.');
  const response = await fetch(API_BASE + '/studio/media/' + kind, {
    method: 'POST', headers: { 'Content-Type': 'application/octet-stream' }, body: file, redirect: 'error',
  });
  if (!response.ok) throw Error(await readErrorMessage(response, 'Could not import this file'));
  return response.json();
}

export const scanPauses = (clip: Clip) =>
  request<Pick<Edit, 'revision' | 'cuts'>>(studioPath(clip) + '/pauses', 'Could not check pauses', { method: 'POST' });
