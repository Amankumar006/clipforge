import { useEffect, useMemo, useState } from 'react';
import {
  AlertTriangle,
  CalendarClock,
  Check,
  ChevronDown,
  ChevronUp,
  Copy,
  Loader2,
  RefreshCw,
  Smartphone,
  Sparkles,
  X,
  Youtube,
} from 'lucide-react';
import type {
  ChannelProfileInfo,
  Clip,
  ClipMetadataResponse,
  TitleCandidate,
  YouTubeChannel,
  YouTubeChannelScheduleResponse,
  YouTubePrivacy,
  YouTubeUploadRequest,
} from '@/types';
import { generateClipMetadata, getMetadataProfiles, getYouTubeChannelSchedule } from '@/api';

const MOBILE_PREVIEW_LIMIT = 40;
const MAX_TAGS_TOTAL_CHARS = 500;

const CATEGORIES = [
  { id: '24', label: 'Entertainment' },
  { id: '1', label: 'Film & Animation' },
  { id: '22', label: 'People & Blogs' },
  { id: '23', label: 'Comedy' },
  { id: '20', label: 'Gaming' },
  { id: '27', label: 'Education' },
  { id: '28', label: 'Science & Technology' },
];

function toLocalInputValue(date: Date): string {
  const pad = (n: number) => n.toString().padStart(2, '0');
  return `${date.getFullYear()}-${pad(date.getMonth() + 1)}-${pad(date.getDate())}T${pad(
    date.getHours(),
  )}:${pad(date.getMinutes())}`;
}

function nextSlotDate(dayOffset: number, hour: number, minute: number): Date {
  const d = new Date();
  d.setDate(d.getDate() + dayOffset);
  d.setHours(hour, minute, 0, 0);
  if (d.getTime() <= Date.now() + 5 * 60_000) {
    d.setDate(d.getDate() + 1);
  }
  return d;
}

function mobilePreview(text: string): { text: string; truncated: boolean } {
  const trimmed = text.trim();
  if (trimmed.length <= MOBILE_PREVIEW_LIMIT) {
    return { text: trimmed, truncated: false };
  }
  let cut = trimmed.slice(0, MOBILE_PREVIEW_LIMIT).trimEnd();
  if (cut.includes(' ') && cut.length > MOBILE_PREVIEW_LIMIT - 12) {
    cut = cut.slice(0, cut.lastIndexOf(' ')).trimEnd();
  }
  return { text: `${cut}…`, truncated: true };
}

function countTagsChars(tagsRaw: string): number {
  const cleaned = tagsRaw
    .split(',')
    .map((t) => t.trim().replace(/^#/, ''))
    .filter(Boolean);
  return cleaned.join(',').length;
}

interface ScheduleModalProps {
  clip: Clip;
  channels: YouTubeChannel[];
  onClose: () => void;
  onConnectYouTube: () => void;
  onSubmit: (payload: YouTubeUploadRequest) => Promise<void>;
}

export function ScheduleModal({
  clip,
  channels,
  onClose,
  onConnectYouTube,
  onSubmit,
}: ScheduleModalProps) {
  const [channelId, setChannelId] = useState(channels[0]?.id ?? '');
  const [title, setTitle] = useState(clip.title.slice(0, 100));
  const [description, setDescription] = useState(
    clip.reason ? `${clip.reason}\n\n#shorts` : '#shorts',
  );
  const [tagsRaw, setTagsRaw] = useState('shorts');
  const [mode, setMode] = useState<'schedule' | YouTubePrivacy>('schedule');
  const [scheduleAt, setScheduleAt] = useState(() => toLocalInputValue(nextSlotDate(0, 21, 30)));
  const [categoryId, setCategoryId] = useState('24');
  const [language, setLanguage] = useState('en');
  const [audioLanguage, setAudioLanguage] = useState('en');
  const [madeForKids, setMadeForKids] = useState(false);
  const [notifySubscribers, setNotifySubscribers] = useState(true);

  // Shorts packaging state (reuses existing Groq client via /clips/metadata)
  const [profiles, setProfiles] = useState<ChannelProfileInfo[]>([]);
  const [profileKey, setProfileKey] = useState('default');
  const [sourceTitle, setSourceTitle] = useState('');
  const [creatorCredit, setCreatorCredit] = useState('');
  const [extraContext, setExtraContext] = useState('');
  const [generating, setGenerating] = useState(false);
  const [genError, setGenError] = useState<string | null>(null);
  const [draft, setDraft] = useState<ClipMetadataResponse | null>(null);
  const [showAllTitles, setShowAllTitles] = useState(false);
  const [copiedComment, setCopiedComment] = useState(false);

  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  // Live channel schedule & spacing diagnostics
  const [scheduleData, setScheduleData] = useState<YouTubeChannelScheduleResponse | null>(null);
  const [scheduleLoading, setScheduleLoading] = useState(false);
  const [scheduleError, setScheduleError] = useState<string | null>(null);

  const tzLabel = Intl.DateTimeFormat().resolvedOptions().timeZone;
  const tzOffsetMinutes = useMemo(() => -new Date().getTimezoneOffset(), []);
  const liveMobile = useMemo(() => mobilePreview(title), [title]);
  const tagsCharCount = useMemo(() => countTagsChars(tagsRaw), [tagsRaw]);

  useEffect(() => {
    if (!channelId || mode !== 'schedule') {
      setScheduleData(null);
      setScheduleError(null);
      return;
    }
    const parsed = new Date(scheduleAt);
    const candidateIso = !Number.isNaN(parsed.getTime()) ? parsed.toISOString() : null;
    let active = true;
    const timer = setTimeout(() => {
      setScheduleLoading(true);
      setScheduleError(null);
      void getYouTubeChannelSchedule(channelId, {
        tzOffsetMinutes,
        candidatePublishAt: candidateIso,
      })
        .then((res) => {
          if (active) setScheduleData(res);
        })
        .catch((err) => {
          if (active) {
            setScheduleData(null);
            setScheduleError(err instanceof Error ? err.message : 'Could not load schedule.');
          }
        })
        .finally(() => {
          if (active) setScheduleLoading(false);
        });
    }, 300);
    return () => {
      active = false;
      clearTimeout(timer);
    };
  }, [channelId, mode, scheduleAt, tzOffsetMinutes]);

  useEffect(() => {
    let active = true;
    void getMetadataProfiles()
      .then((res) => {
        if (!active) return;
        setProfiles(res.profiles);
        const matched = res.profiles.find(
          (p) => p.channel_id && p.channel_id === (channels[0]?.id ?? ''),
        );
        if (matched) setProfileKey(matched.key);
      })
      .catch(() => undefined);
    return () => {
      active = false;
    };
  }, [channels]);

  const handleSelectChannel = (nextId: string) => {
    setChannelId(nextId);
    const matched = profiles.find((p) => p.channel_id && p.channel_id === nextId);
    if (matched) setProfileKey(matched.key);
  };

  const applyTitle = (cand: TitleCandidate) => {
    setTitle(cand.text.slice(0, 100));
  };

  const handleGenerate = async (forceRefresh: boolean) => {
    setGenerating(true);
    setGenError(null);
    try {
      const result = await generateClipMetadata({
        job_id: clip.job_id,
        filename: clip.filename,
        profile_key: profileKey,
        channel_id: channelId || null,
        source_title: sourceTitle,
        creator_credit: creatorCredit,
        context: extraContext,
        force_refresh: forceRefresh,
      });
      setDraft(result);
      if (result.top_titles.length > 0) {
        setTitle(result.top_titles[0].text.slice(0, 100));
      }
      if (result.description) {
        setDescription(result.description);
      }
      if (result.tags.length > 0) {
        setTagsRaw(result.tags.join(', '));
      }
      setCategoryId(result.default_category_id || '24');
      setLanguage(result.default_language || 'en');
      setAudioLanguage(result.default_audio_language || 'en');
    } catch (err) {
      setGenError(err instanceof Error ? err.message : 'Failed to draft Shorts packaging.');
    } finally {
      setGenerating(false);
    }
  };

  const copyPinnedComment = async () => {
    if (!draft?.pinned_comment) return;
    try {
      await navigator.clipboard.writeText(draft.pinned_comment);
      setCopiedComment(true);
      setTimeout(() => setCopiedComment(false), 1800);
    } catch {
      // ignore clipboard errors
    }
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    if (!channelId) {
      setError('Select a connected YouTube channel.');
      return;
    }
    if (!title.trim()) {
      setError('Enter a video title.');
      return;
    }
    if (tagsCharCount > MAX_TAGS_TOTAL_CHARS) {
      setError(`Tags exceed YouTube's ${MAX_TAGS_TOTAL_CHARS}-character limit.`);
      return;
    }
    let publishAtIso: string | null = null;
    let privacy: YouTubePrivacy = mode === 'schedule' ? 'private' : mode;
    if (mode === 'schedule') {
      const parsed = new Date(scheduleAt);
      if (Number.isNaN(parsed.getTime()) || parsed.getTime() <= Date.now()) {
        setError('Pick a future date and time to schedule.');
        return;
      }
      publishAtIso = parsed.toISOString();
      privacy = 'private';
    }
    const tags = tagsRaw
      .split(',')
      .map((t) => t.trim().replace(/^#/, ''))
      .filter(Boolean);

    setSubmitting(true);
    try {
      await onSubmit({
        job_id: clip.job_id,
        filename: clip.filename,
        channel_id: channelId,
        title: title.trim(),
        description,
        tags,
        category_id: categoryId,
        privacy_status: privacy,
        publish_at: publishAtIso,
        made_for_kids: madeForKids,
        notify_subscribers: notifySubscribers,
        default_language: language,
        default_audio_language: audioLanguage || null,
      });
      onClose();
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to start upload.');
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4 backdrop-blur-sm"
      onClick={(e) => {
        if (e.target === e.currentTarget && !submitting) onClose();
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="schedule-modal-title"
        className="flex max-h-[92vh] w-full max-w-2xl flex-col overflow-hidden rounded-2xl bg-white shadow-2xl"
      >
        <div className="flex items-center justify-between border-b border-zinc-200 px-5 py-4">
          <div className="flex items-center gap-2">
            <Youtube className="h-5 w-5 text-red-600" />
            <h2 id="schedule-modal-title" className="text-base font-semibold text-zinc-900">
              Push to YouTube Shorts
            </h2>
          </div>
          <button
            type="button"
            aria-label="Close modal"
            disabled={submitting}
            onClick={onClose}
            className="rounded-lg p-1 text-zinc-400 transition-colors hover:bg-zinc-100 hover:text-zinc-700"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <form onSubmit={(e) => void handleSubmit(e)} className="overflow-y-auto px-5 py-4 space-y-4">
          <div className="flex items-center gap-3 rounded-xl border border-zinc-200 bg-zinc-50 p-2.5">
            <div className="h-16 w-9 shrink-0 overflow-hidden rounded bg-black">
              <video
                src={`${clip.file_url}#t=0.1`}
                preload="metadata"
                muted
                playsInline
                className="h-full w-full object-contain"
              />
            </div>
            <div className="min-w-0 flex-1">
              <p className="truncate text-sm font-medium text-zinc-900">{clip.title}</p>
              <p className="truncate font-mono text-xs text-zinc-500">
                {clip.job_id}/{clip.filename}
              </p>
            </div>
          </div>

          {/* Grounded Shorts Packaging Assistant */}
          <section className="space-y-3 rounded-xl border border-zinc-200 bg-zinc-50/80 p-3.5">
            <div className="flex flex-wrap items-center justify-between gap-2">
              <div className="flex items-center gap-1.5">
                <Sparkles className="h-4 w-4 text-zinc-700" />
                <h3 className="text-xs font-semibold text-zinc-900">Draft title, caption &amp; tags</h3>
                {draft?.cached && (
                  <span className="rounded-full bg-zinc-200 px-2 py-0.5 text-[10px] font-medium text-zinc-700">
                    Cached
                  </span>
                )}
                {draft?.ranking_mode === 'heuristic_fallback' && (
                  <span className="rounded-full bg-amber-100 px-2 py-0.5 text-[10px] font-medium text-amber-800">
                    Heuristic rank
                  </span>
                )}
              </div>
              <div className="flex items-center gap-1.5">
                {profiles.length > 0 && (
                  <select
                    aria-label="Channel profile"
                    value={profileKey}
                    onChange={(e) => setProfileKey(e.target.value)}
                    className="h-8 rounded-md border border-zinc-300 bg-white px-2 text-[11px] text-zinc-800 outline-none focus:border-zinc-900"
                  >
                    {profiles.map((p) => (
                      <option key={p.key} value={p.key}>
                        {p.label}
                      </option>
                    ))}
                  </select>
                )}
                <button
                  type="button"
                  disabled={generating}
                  onClick={() => void handleGenerate(false)}
                  className="inline-flex h-8 items-center gap-1.5 rounded-md bg-zinc-900 px-3 text-[11px] font-medium text-white hover:bg-zinc-800 disabled:opacity-50"
                >
                  {generating ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Sparkles className="h-3.5 w-3.5" />
                  )}
                  {generating ? 'Drafting…' : draft ? 'Load draft' : 'Generate draft'}
                </button>
                {draft && (
                  <button
                    type="button"
                    disabled={generating}
                    onClick={() => void handleGenerate(true)}
                    title="Bypass cache and regenerate"
                    className="inline-flex h-8 items-center gap-1 rounded-md border border-zinc-300 bg-white px-2 text-[11px] font-medium text-zinc-700 hover:bg-zinc-100 disabled:opacity-50"
                  >
                    <RefreshCw className="h-3 w-3" />
                  </button>
                )}
              </div>
            </div>

            <div className="grid grid-cols-1 gap-2 sm:grid-cols-2">
              <input
                id="pkg-source-title"
                name="pkg-source-title"
                type="text"
                value={sourceTitle}
                onChange={(e) => setSourceTitle(e.target.value)}
                placeholder="Source title / show & episode (optional)"
                className="h-8 rounded-md border border-zinc-300 bg-white px-2.5 text-xs outline-none focus:border-zinc-900"
              />
              <input
                id="pkg-creator-credit"
                name="pkg-creator-credit"
                type="text"
                value={creatorCredit}
                onChange={(e) => setCreatorCredit(e.target.value)}
                placeholder="Creator credit @handle (optional)"
                className="h-8 rounded-md border border-zinc-300 bg-white px-2.5 text-xs outline-none focus:border-zinc-900"
              />
            </div>
            <input
              id="pkg-context"
              name="pkg-context"
              type="text"
              value={extraContext}
              onChange={(e) => setExtraContext(e.target.value)}
              placeholder="Context or what happens in seconds 0–3 (optional)"
              className="h-8 w-full rounded-md border border-zinc-300 bg-white px-2.5 text-xs outline-none focus:border-zinc-900"
            />

            {genError && (
              <p className="rounded-md bg-red-50 px-2.5 py-1.5 text-xs text-red-700">{genError}</p>
            )}

            {draft && (
              <div className="space-y-3 pt-1">
                {draft.warnings.length > 0 && (
                  <div className="flex items-start gap-2 rounded-lg border border-amber-200 bg-amber-50 px-3 py-2 text-[11px] text-amber-900">
                    <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                    <ul className="space-y-0.5">
                      {draft.warnings.map((w, i) => (
                        <li key={i}>{w}</li>
                      ))}
                    </ul>
                  </div>
                )}

                <div className="space-y-1.5">
                  <p className="text-[11px] font-medium text-zinc-600">
                    Top 3 distinct choices (click to use):
                  </p>
                  <div className="space-y-1.5">
                    {draft.top_titles.map((cand) => {
                      const selected = title.trim() === cand.text.trim();
                      return (
                        <button
                          key={`${cand.rank}-${cand.text}`}
                          type="button"
                          onClick={() => applyTitle(cand)}
                          className={`w-full rounded-lg border px-3 py-2 text-left transition-colors ${
                            selected
                              ? 'border-zinc-900 bg-white ring-1 ring-zinc-900'
                              : 'border-zinc-200 bg-white hover:border-zinc-400'
                          }`}
                        >
                          <div className="flex items-start justify-between gap-2">
                            <span className="text-xs font-semibold text-zinc-900">{cand.text}</span>
                            <div className="flex shrink-0 items-center gap-1">
                              <span className="rounded bg-zinc-100 px-1.5 py-0.5 font-mono text-[10px] text-zinc-600">
                                {cand.angle}
                              </span>
                              <span className="font-mono text-[10px] text-zinc-400">
                                {cand.char_count}/100
                              </span>
                            </div>
                          </div>
                          <div className="mt-1 flex items-center gap-1.5 text-[11px] text-zinc-500">
                            <Smartphone className="h-3 w-3 shrink-0" />
                            <span className="truncate">
                              Mobile: <span className="font-medium text-zinc-700">{cand.mobile_preview}</span>
                            </span>
                          </div>
                          {cand.reason && (
                            <p className="mt-0.5 text-[11px] text-zinc-500">{cand.reason}</p>
                          )}
                          {cand.warnings.length > 0 && (
                            <p className="mt-0.5 text-[10px] text-amber-700">{cand.warnings[0]}</p>
                          )}
                        </button>
                      );
                    })}
                  </div>
                </div>

                {draft.all_titles.length > draft.top_titles.length && (
                  <div>
                    <button
                      type="button"
                      onClick={() => setShowAllTitles((v) => !v)}
                      className="inline-flex items-center gap-1 text-[11px] font-medium text-zinc-600 hover:text-zinc-900"
                    >
                      {showAllTitles ? (
                        <ChevronUp className="h-3.5 w-3.5" />
                      ) : (
                        <ChevronDown className="h-3.5 w-3.5" />
                      )}
                      {showAllTitles
                        ? 'Hide other candidates'
                        : `View all ${draft.all_titles.length} ranked candidates`}
                    </button>
                    {showAllTitles && (
                      <div className="mt-1.5 space-y-1">
                        {draft.all_titles.map((cand) => (
                          <button
                            key={`all-${cand.rank}-${cand.text}`}
                            type="button"
                            onClick={() => applyTitle(cand)}
                            className="flex w-full items-center justify-between gap-2 rounded-md border border-zinc-200 bg-white px-2.5 py-1.5 text-left text-[11px] hover:border-zinc-400"
                          >
                            <span className="truncate text-zinc-800">
                              <span className="mr-1.5 font-mono text-zinc-400">#{cand.rank}</span>
                              {cand.text}
                            </span>
                            <span className="shrink-0 font-mono text-[10px] text-zinc-400">
                              {cand.angle} · {cand.char_count}c
                            </span>
                          </button>
                        ))}
                      </div>
                    )}
                  </div>
                )}

                {draft.pinned_comment && (
                  <div className="flex items-start justify-between gap-2 rounded-lg border border-zinc-200 bg-white px-3 py-2">
                    <div className="min-w-0">
                      <p className="text-[10px] font-semibold uppercase tracking-wide text-zinc-400">
                        Pinned comment idea
                      </p>
                      <p className="mt-0.5 text-xs text-zinc-800">{draft.pinned_comment}</p>
                    </div>
                    <button
                      type="button"
                      onClick={() => void copyPinnedComment()}
                      className="inline-flex h-7 shrink-0 items-center gap-1 rounded border border-zinc-200 px-2 text-[11px] font-medium text-zinc-700 hover:bg-zinc-50"
                    >
                      {copiedComment ? (
                        <Check className="h-3 w-3 text-emerald-600" />
                      ) : (
                        <Copy className="h-3 w-3" />
                      )}
                      {copiedComment ? 'Copied' : 'Copy'}
                    </button>
                  </div>
                )}

                <p className="text-[11px] text-zinc-400">
                  Drafts are experiments, not guarantees of views. Review and edit below before uploading.
                </p>
              </div>
            )}
          </section>

          {channels.length === 0 ? (
            <div className="rounded-xl border border-dashed border-zinc-300 bg-zinc-50 p-6 text-center space-y-3">
              <p className="text-sm text-zinc-700">
                No YouTube channel is connected yet. Connect a channel to upload and schedule
                directly from ClipForge.
              </p>
              <button
                type="button"
                onClick={onConnectYouTube}
                className="inline-flex h-9 items-center gap-2 rounded-lg bg-red-600 px-4 text-xs font-medium text-white hover:bg-red-700"
              >
                <Youtube className="h-4 w-4" />
                Connect YouTube
              </button>
            </div>
          ) : (
            <>
              <div className="space-y-1.5">
                <label className="text-xs font-medium text-zinc-700">Channel</label>
                <div className="flex flex-wrap gap-2">
                  {channels.map((ch) => {
                    const active = ch.id === channelId;
                    return (
                      <button
                        key={ch.id}
                        type="button"
                        onClick={() => handleSelectChannel(ch.id)}
                        className={`flex items-center gap-2 rounded-lg border px-3 py-2 text-xs font-medium transition-colors ${
                          active
                            ? 'border-zinc-900 bg-zinc-900 text-white'
                            : 'border-zinc-200 bg-white text-zinc-700 hover:bg-zinc-50'
                        }`}
                      >
                        {ch.thumbnail_url && (
                          <img
                            src={ch.thumbnail_url}
                            alt=""
                            className="h-4 w-4 rounded-full object-cover"
                          />
                        )}
                        <span>{ch.title}</span>
                      </button>
                    );
                  })}
                </div>
              </div>

              <div className="space-y-1">
                <div className="flex items-center justify-between">
                  <label htmlFor="yt-title" className="text-xs font-medium text-zinc-700">
                    Title
                  </label>
                  <span className="font-mono text-[11px] text-zinc-400">{title.length}/100</span>
                </div>
                <input
                  id="yt-title"
                  name="yt-title"
                  type="text"
                  maxLength={100}
                  required
                  value={title}
                  onChange={(e) => setTitle(e.target.value)}
                  className="h-10 w-full rounded-lg border border-zinc-300 px-3 text-sm outline-none focus:border-zinc-900"
                />
                {title.trim() && (
                  <p className="flex items-center gap-1.5 text-[11px] text-zinc-500">
                    <Smartphone className="h-3 w-3 shrink-0" />
                    <span>
                      Mobile preview (~40 chars):{' '}
                      <span className="font-medium text-zinc-700">{liveMobile.text}</span>
                      {liveMobile.truncated ? ' (truncated on small feeds)' : ''}
                    </span>
                  </p>
                )}
              </div>

              <div className="space-y-1">
                <div className="flex items-center justify-between">
                  <label htmlFor="yt-desc" className="text-xs font-medium text-zinc-700">
                    Description &amp; hashtags
                  </label>
                  <span className="font-mono text-[11px] text-zinc-400">
                    {description.length}/5000
                  </span>
                </div>
                <textarea
                  id="yt-desc"
                  name="yt-desc"
                  rows={5}
                  maxLength={5000}
                  value={description}
                  onChange={(e) => setDescription(e.target.value)}
                  className="w-full rounded-lg border border-zinc-300 px-3 py-2 text-sm outline-none focus:border-zinc-900"
                />
                <p className="text-[11px] text-zinc-400">
                  Keep key search terms in the first two lines and use 3–5 relevant, spaced hashtags.
                </p>
              </div>

              <div className="space-y-1">
                <div className="flex items-center justify-between">
                  <label htmlFor="yt-tags" className="text-xs font-medium text-zinc-700">
                    Tags (comma-separated)
                  </label>
                  <span
                    className={`font-mono text-[11px] ${
                      tagsCharCount > MAX_TAGS_TOTAL_CHARS ? 'text-red-600' : 'text-zinc-400'
                    }`}
                  >
                    {tagsCharCount}/{MAX_TAGS_TOTAL_CHARS}
                  </span>
                </div>
                <input
                  id="yt-tags"
                  name="yt-tags"
                  type="text"
                  value={tagsRaw}
                  onChange={(e) => setTagsRaw(e.target.value)}
                  placeholder="topic, creator name, alternate spelling, shorts"
                  className="h-9 w-full rounded-lg border border-zinc-300 px-3 text-sm outline-none focus:border-zinc-900"
                />
              </div>

              <div className="space-y-2">
                <label className="text-xs font-medium text-zinc-700">Visibility</label>
                <div className="grid grid-cols-4 gap-1.5 rounded-lg bg-zinc-100 p-1 text-xs font-medium">
                  {(
                    [
                      ['schedule', 'Schedule'],
                      ['public', 'Public now'],
                      ['unlisted', 'Unlisted'],
                      ['private', 'Private'],
                    ] as const
                  ).map(([val, label]) => (
                    <button
                      key={val}
                      type="button"
                      onClick={() => setMode(val)}
                      className={`rounded-md py-1.5 transition-colors ${
                        mode === val
                          ? 'bg-white text-zinc-900 shadow-sm'
                          : 'text-zinc-500 hover:text-zinc-900'
                      }`}
                    >
                      {label}
                    </button>
                  ))}
                </div>

                {mode === 'schedule' && (
                  <div className="space-y-2 rounded-lg border border-zinc-200 bg-zinc-50 p-3">
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <input
                        id="yt-schedule-at"
                        name="yt-schedule-at"
                        type="datetime-local"
                        value={scheduleAt}
                        onChange={(e) => setScheduleAt(e.target.value)}
                        className="h-9 rounded-md border border-zinc-300 bg-white px-2.5 text-sm outline-none focus:border-zinc-900"
                      />
                      <span className="text-[11px] text-zinc-500">Timezone: {tzLabel}</span>
                    </div>
                    <div className="flex flex-wrap items-center gap-1.5">
                      {scheduleData?.suggested_publish_at && (
                        <button
                          type="button"
                          onClick={() =>
                            setScheduleAt(
                              toLocalInputValue(new Date(scheduleData.suggested_publish_at)),
                            )
                          }
                          className="rounded-md bg-zinc-900 px-2.5 py-1 text-[11px] font-medium text-white hover:bg-zinc-800"
                        >
                          Use next open slot (
                          {new Date(scheduleData.suggested_publish_at).toLocaleString(undefined, {
                            month: 'short',
                            day: 'numeric',
                            hour: 'numeric',
                            minute: '2-digit',
                          })}
                          )
                        </button>
                      )}
                      {[
                        { label: '9:30 AM', date: nextSlotDate(0, 9, 30) },
                        { label: '4:00 PM', date: nextSlotDate(0, 16, 0) },
                        { label: '9:30 PM', date: nextSlotDate(0, 21, 30) },
                      ].map((slot) => (
                        <button
                          key={slot.label}
                          type="button"
                          onClick={() => setScheduleAt(toLocalInputValue(slot.date))}
                          className="rounded-md border border-zinc-200 bg-white px-2 py-1 text-[11px] font-medium text-zinc-600 hover:border-zinc-400 hover:text-zinc-900"
                        >
                          {slot.label} (
                          {slot.date.toLocaleDateString(undefined, {
                            month: 'short',
                            day: 'numeric',
                          })}
                          )
                        </button>
                      ))}
                    </div>

                    {scheduleLoading && (
                      <p className="inline-flex items-center gap-1.5 text-[11px] text-zinc-500">
                        <Loader2 className="h-3 w-3 animate-spin" />
                        Checking live channel schedule…
                      </p>
                    )}

                    {scheduleError && (
                      <p className="text-[11px] text-red-600">{scheduleError}</p>
                    )}

                    {scheduleData && (
                      <div className="space-y-2 border-t border-zinc-200 pt-2">
                        {scheduleData.warnings.length > 0 && (
                          <div className="flex items-start gap-2 rounded-md border border-amber-200 bg-amber-50 px-2.5 py-1.5 text-[11px] text-amber-900">
                            <AlertTriangle className="mt-0.5 h-3.5 w-3.5 shrink-0" />
                            <ul className="space-y-0.5">
                              {scheduleData.warnings.map((w, i) => (
                                <li key={i}>{w}</li>
                              ))}
                            </ul>
                          </div>
                        )}
                        <div className="space-y-1">
                          <p className="text-[11px] font-medium text-zinc-600">
                            Already on channel · {scheduleData.published_today.length} published today,{' '}
                            {scheduleData.scheduled.length} upcoming
                          </p>
                          {scheduleData.scheduled.length === 0 ? (
                            <p className="text-[11px] text-zinc-400">
                              No upcoming scheduled uploads yet.
                            </p>
                          ) : (
                            <ul className="max-h-28 space-y-1 overflow-y-auto pr-1">
                              {scheduleData.scheduled.map((slot) => (
                                <li
                                  key={`${slot.source}-${slot.id}`}
                                  className="flex items-center justify-between gap-2 rounded bg-white px-2 py-1 text-[11px] ring-1 ring-zinc-200/80"
                                >
                                  <span className="truncate text-zinc-800">{slot.title}</span>
                                  <span className="flex shrink-0 items-center gap-1.5 text-[10px] text-zinc-500">
                                    <span
                                      className={`rounded px-1 py-0.5 font-medium ${
                                        slot.source === 'youtube'
                                          ? 'bg-emerald-50 text-emerald-700'
                                          : 'bg-amber-50 text-amber-800'
                                      }`}
                                    >
                                      {slot.source === 'youtube' ? 'YouTube' : slot.status || 'Queued'}
                                    </span>
                                    <span className="font-mono">
                                      {new Date(slot.publish_at).toLocaleString(undefined, {
                                        month: 'short',
                                        day: 'numeric',
                                        hour: 'numeric',
                                        minute: '2-digit',
                                      })}
                                    </span>
                                  </span>
                                </li>
                              ))}
                            </ul>
                          )}
                        </div>
                      </div>
                    )}
                  </div>
                )}
              </div>

              <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                <div className="space-y-1">
                  <label htmlFor="yt-category" className="text-xs font-medium text-zinc-700">
                    Category
                  </label>
                  <select
                    id="yt-category"
                    value={categoryId}
                    onChange={(e) => setCategoryId(e.target.value)}
                    className="h-9 w-full rounded-lg border border-zinc-300 bg-white px-2.5 text-xs outline-none focus:border-zinc-900"
                  >
                    {CATEGORIES.map((c) => (
                      <option key={c.id} value={c.id}>
                        {c.label}
                      </option>
                    ))}
                  </select>
                </div>
                <div className="space-y-1">
                  <label htmlFor="yt-lang" className="text-xs font-medium text-zinc-700">
                    Language
                  </label>
                  <select
                    id="yt-lang"
                    value={language}
                    onChange={(e) => setLanguage(e.target.value)}
                    className="h-9 w-full rounded-lg border border-zinc-300 bg-white px-2.5 text-xs outline-none focus:border-zinc-900"
                  >
                    <option value="en">English</option>
                    <option value="en-IN">English (India)</option>
                    <option value="hi">Hindi</option>
                  </select>
                </div>
                <div className="space-y-1">
                  <label htmlFor="yt-audio-lang" className="text-xs font-medium text-zinc-700">
                    Audio language
                  </label>
                  <select
                    id="yt-audio-lang"
                    value={audioLanguage}
                    onChange={(e) => setAudioLanguage(e.target.value)}
                    className="h-9 w-full rounded-lg border border-zinc-300 bg-white px-2.5 text-xs outline-none focus:border-zinc-900"
                  >
                    <option value="en">English</option>
                    <option value="hi">Hindi</option>
                    <option value="zh">Chinese</option>
                    <option value="ja">Japanese</option>
                    <option value="ko">Korean</option>
                  </select>
                </div>
              </div>

              <div className="flex flex-wrap gap-5 text-xs text-zinc-700">
                <label className="flex items-center gap-2">
                  <input
                    id="yt-made-for-kids"
                    type="checkbox"
                    checked={madeForKids}
                    onChange={(e) => setMadeForKids(e.target.checked)}
                    className="h-3.5 w-3.5 rounded border-zinc-300"
                  />
                  Made for kids
                </label>
                <label className="flex items-center gap-2">
                  <input
                    id="yt-notify-subs"
                    type="checkbox"
                    checked={notifySubscribers}
                    onChange={(e) => setNotifySubscribers(e.target.checked)}
                    className="h-3.5 w-3.5 rounded border-zinc-300"
                  />
                  Notify subscribers
                </label>
              </div>
            </>
          )}

          {error && <p className="rounded-lg bg-red-50 px-3 py-2 text-xs text-red-700">{error}</p>}

          <div className="flex items-center justify-end gap-2 border-t border-zinc-200 pt-4">
            <button
              type="button"
              disabled={submitting}
              onClick={onClose}
              className="h-9 rounded-lg border border-zinc-200 px-4 text-xs font-medium text-zinc-700 hover:bg-zinc-50"
            >
              Cancel
            </button>
            {channels.length > 0 && (
              <button
                type="submit"
                disabled={submitting}
                className="inline-flex h-9 items-center gap-1.5 rounded-lg bg-red-600 px-4 text-xs font-medium text-white hover:bg-red-700 disabled:opacity-50"
              >
                {submitting ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <CalendarClock className="h-3.5 w-3.5" />
                )}
                {mode === 'schedule' ? 'Upload & Schedule' : 'Upload to YouTube'}
              </button>
            )}
          </div>
        </form>
      </div>
    </div>
  );
}
