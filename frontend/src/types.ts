export interface Clip {
  title: string;
  start: number | null;
  end: number | null;
  file_url: string;
  filename: string;
  job_id: string;
  score: number;
  score_parts?: Record<string, number> | null;
  reason: string;
  size_bytes?: number;
}

export type JobStatus = 'queued' | 'processing' | 'completed' | 'failed';

export interface JobState {
  status: JobStatus;
  stage: string;
  clips: Clip[];
  error?: string;
}

export interface LibraryJob {
  job_id: string;
  updated_at: string;
  clips: Clip[];
}

export interface YouTubeOAuthClient {
  key: string;
  label: string;
  redirect_uri: string;
}

export interface YouTubeChannel {
  id: string;
  title: string;
  custom_url: string;
  thumbnail_url: string;
  connected_at: string;
  client_key: string;
}

export interface YouTubeStatus {
  configured: boolean;
  redirect_uri: string;
  secrets_file_path: string;
  clients: YouTubeOAuthClient[];
  channels: YouTubeChannel[];
}

export type YouTubePrivacy = 'public' | 'unlisted' | 'private';
export type YouTubeUploadStatus = 'queued' | 'uploading' | 'completed' | 'failed';

export interface YouTubeUploadRequest {
  job_id: string;
  filename: string;
  channel_id: string;
  title: string;
  description: string;
  tags: string[];
  category_id: string;
  privacy_status: YouTubePrivacy;
  publish_at: string | null;
  made_for_kids: boolean;
  notify_subscribers: boolean;
  default_language: string;
  default_audio_language: string | null;
}

export interface YouTubeUploadRecord {
  upload_id: string;
  status: YouTubeUploadStatus;
  progress: number;
  channel_id: string;
  channel_title: string;
  title: string;
  filename: string;
  job_id: string;
  privacy_status: YouTubePrivacy;
  publish_at: string | null;
  video_id: string | null;
  video_url: string | null;
  error: string | null;
  created_at?: string;
  updated_at?: string;
  attempts?: number;
  needs_verification?: boolean;
}

export interface YouTubeUploadPatchRequest {
  publish_at?: string | null;
  title?: string | null;
  description?: string | null;
  tags?: string[] | null;
  privacy_status?: YouTubePrivacy | null;
}

export interface YouTubeScheduledSlot {
  id: string;
  title: string;
  publish_at: string;
  privacy_status: string;
  source: 'youtube' | 'local_queue';
  status: string;
  video_url: string | null;
}

export interface YouTubeChannelScheduleResponse {
  channel_id: string;
  tz_offset_minutes: number;
  max_per_day: number;
  min_gap_hours: number;
  scheduled: YouTubeScheduledSlot[];
  published_today: YouTubeScheduledSlot[];
  daily_counts: Record<string, number>;
  warnings: string[];
  suggested_publish_at: string;
}

export interface ChannelProfileInfo {
  key: string;
  label: string;
  niche: string;
  tone: string;
  channel_id: string;
  default_category_id: string;
  default_language: string;
  default_audio_language: string;
  example_count: number;
  source: 'local' | 'example';
}

export interface ChannelProfilesResponse {
  has_local_file: boolean;
  local_file_path: string;
  profiles: ChannelProfileInfo[];
}

export interface TitleCandidate {
  text: string;
  angle: string;
  char_count: number;
  mobile_preview: string;
  truncated_on_mobile: boolean;
  reason: string;
  rank: number;
  score: number;
  warnings: string[];
}

export interface ClipMetadataRequest {
  job_id: string;
  filename: string;
  profile_key?: string | null;
  channel_id?: string | null;
  source_title?: string;
  creator_credit?: string;
  context?: string;
  force_refresh?: boolean;
}

export interface ClipMetadataResponse {
  job_id: string;
  filename: string;
  profile_key: string;
  profile_label: string;
  cached: boolean;
  transcript_source: 'ass' | 'timed_words' | 'candidates_excerpt' | 'user_context';
  opening_excerpt: string;
  top_titles: TitleCandidate[];
  all_titles: TitleCandidate[];
  description: string;
  hashtags: string[];
  tags: string[];
  tags_char_count: number;
  pinned_comment: string;
  target_queries: string[];
  warnings: string[];
  default_category_id: string;
  default_language: string;
  default_audio_language: string;
  ranking_mode: 'llm' | 'heuristic_fallback';
  generated_at: string;
}

export type BrandingMode = 'watermark' | 'cinema_frame';
export type WatermarkPosition = 'top-left' | 'top-right' | 'bottom-left' | 'bottom-right';
export type BrandingJobStatus = 'queued' | 'rendering' | 'completed' | 'failed';

export interface BrandingConfig {
  label: string;
  mode: BrandingMode;
  logo_key: string;
  remove_dark_bg: boolean;
  position: WatermarkPosition;
  scale_pct: number;
  opacity_pct: number;
  wordmark: string;
  handle: string;
  tagline: string;
  kicker: string;
  title: string;
  subtitle: string;
  accent_hex: string;
  glow_hex: string;
}

export interface BrandingProfile extends BrandingConfig {
  key: string;
  source: 'local' | 'example';
}

export interface BrandingProfilesResponse {
  has_local_file: boolean;
  profiles: BrandingProfile[];
}

export interface BrandingPreviewResponse {
  image_data_url: string;
  source_width: number;
  source_height: number;
  frame_width: number;
  frame_height: number;
}

export interface BrandingJobRecord {
  render_id: string;
  status: BrandingJobStatus;
  job_id: string;
  source_filename: string;
  output_filename: string | null;
  file_url: string | null;
  mode: BrandingMode;
  error: string | null;
}
