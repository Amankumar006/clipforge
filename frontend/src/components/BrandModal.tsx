import { useLatestRequest } from '@/hooks/useLatestRequest';
import { usePolling } from '@/hooks/usePolling';
import { useCallback, useEffect, useState } from 'react';
import {
  CheckCircle2,
  Eye,
  Loader2,
  Save,
  Stamp,
  Upload,
  X,
} from 'lucide-react';
import type {
  BrandingConfig,
  BrandingJobRecord,
  BrandingMode,
  BrandingProfile,
  Clip,
  WatermarkPosition,
} from '@/types';
import {
  applyBranding,
  brandingLogoUrl,
  getBrandingJob,
  getBrandingProfiles,
  previewBranding,
  saveBrandingProfile,
  uploadBrandingLogo,
} from '@/api';

const ACCENT_SWATCHES = [
  { label: 'Ice Cyan', accent: '#92E0F5', glow: '#46B4DC' },
  { label: 'Lantern Gold', accent: '#F4B870', glow: '#DC7832' },
  { label: 'Crimson', accent: '#F6867C', glow: '#DC3034' },
  { label: 'Silver', accent: '#E6EDF5', glow: '#8CD4F5' },
  { label: 'Pure White', accent: '#FFFFFF', glow: '#A0B4D0' },
];

const POSITIONS: { value: WatermarkPosition; label: string }[] = [
  { value: 'top-left', label: 'Top left' },
  { value: 'top-right', label: 'Top right' },
  { value: 'bottom-left', label: 'Bottom left' },
  { value: 'bottom-right', label: 'Bottom right' },
];

const DEFAULT_CONFIG: BrandingConfig = {
  label: 'Default Watermark',
  mode: 'watermark',
  logo_key: '',
  remove_dark_bg: false,
  position: 'top-right',
  scale_pct: 14,
  opacity_pct: 85,
  wordmark: '',
  handle: '@YourChannel',
  tagline: 'SHORTS  ·  HIGHLIGHTS',
  kicker: '',
  title: '',
  subtitle: '',
  accent_hex: '#92E0F5',
  glow_hex: '#46B4DC',
};

function configFromProfile(prof: BrandingProfile, clipTitle: string): BrandingConfig {
  return {
    label: prof.label,
    mode: prof.mode,
    logo_key: prof.logo_key,
    remove_dark_bg: prof.remove_dark_bg,
    position: prof.position,
    scale_pct: prof.scale_pct,
    opacity_pct: prof.opacity_pct,
    wordmark: prof.wordmark,
    handle: prof.handle,
    tagline: prof.tagline,
    kicker: prof.kicker,
    title: prof.title || clipTitle.toUpperCase().slice(0, 42),
    subtitle: prof.subtitle,
    accent_hex: prof.accent_hex,
    glow_hex: prof.glow_hex,
  };
}

interface BrandModalProps {
  clip: Clip;
  onClose: () => void;
  onQueued: (id: string) => void;
  onRendered: (record: BrandingJobRecord) => void;
}

export function BrandModal({ clip, onClose, onRendered, onQueued }: BrandModalProps) {
  const [profiles, setProfiles] = useState<BrandingProfile[]>([]);
  const [selectedKey, setSelectedKey] = useState('default');
  const [config, setConfig] = useState<BrandingConfig>(() => ({
    ...DEFAULT_CONFIG,
    title: clip.title.toUpperCase().slice(0, 42),
  }));
  const [previewTime, setPreviewTime] = useState(2);
  const [previewUrl, setPreviewUrl] = useState<string | null>(null);
  const [frameInfo, setFrameInfo] = useState<string | null>(null);
  const [previewing, setPreviewing] = useState(false);
  const [uploadingLogo, setUploadingLogo] = useState(false);
  const [savingProfile, setSavingProfile] = useState(false);
  const [savedNotice, setSavedNotice] = useState<string | null>(null);
  const [renderJob, setRenderJob] = useState<BrandingJobRecord | null>(null);
  const [error, setError] = useState<string | null>(null);

  const { begin: beginPreview } = useLatestRequest();
  const logoRequests = useLatestRequest();
  const [starting, setStarting] = useState(false);
  const runPreview = useCallback(
    async (cfg: BrandingConfig, t: number) => {
      const isCurrent = beginPreview();
      setPreviewing(true);
      setError(null);
      try {
        const res = await previewBranding(clip.job_id, clip.filename, cfg, t);
        if (!isCurrent()) return;
        setPreviewUrl(res.image_data_url);
        setFrameInfo(
          `Source ${res.source_width}×${res.source_height} → Window ${res.frame_width}×${res.frame_height}`,
        );
      } catch (err) {
        if (isCurrent()) setError(err instanceof Error ? err.message : 'Preview failed.');
      } finally {
        if (isCurrent()) setPreviewing(false);
      }
    },
    [clip.filename, clip.job_id, beginPreview],
  );

  useEffect(() => {
    let active = true;
    void getBrandingProfiles()
      .then((res) => {
        if (!active) return;
        setProfiles(res.profiles);
        if (res.profiles.length > 0) {
          const first = res.profiles[0];
          const next = configFromProfile(first, clip.title);
          setSelectedKey(first.key);
          setConfig(next);
          void runPreview(next, 2);
        } else {
          void runPreview(DEFAULT_CONFIG, 2);
        }
      })
      .catch(() => {
        if (active) void runPreview(DEFAULT_CONFIG, 2);
      });
    return () => {
      active = false;
    };
  }, [clip.title, runPreview]);

  const activeId = renderJob && ['queued', 'rendering'].includes(renderJob.status) ? renderJob.render_id : null;
  const { lost, retry } = usePolling(activeId, (signal) => getBrandingJob(activeId!, signal), (next) => {
    setRenderJob(next);
    if (next.status === 'completed') onRendered(next);
    return ['queued', 'rendering'].includes(next.status);
  }, 1000);

  const handleSelectProfile = (key: string) => {
    logoRequests.invalidate();
    setUploadingLogo(false);
    setSelectedKey(key);
    const prof = profiles.find((p) => p.key === key);
    if (!prof) return;
    const next = configFromProfile(prof, clip.title);
    setConfig(next);
    void runPreview(next, previewTime);
  };

  const handleLogoFile = async (file: File | null) => {
    if (!file) return;
    const isCurrent = logoRequests.begin();
    setUploadingLogo(true);
    setError(null);
    try {
      const dataUrl = await new Promise<string>((resolve, reject) => {
        const reader = new FileReader();
        reader.onload = () => resolve(String(reader.result));
        reader.onerror = () => reject(new Error('Could not read image file'));
        reader.readAsDataURL(file);
      });
      const safeKey = (selectedKey || 'custom').replace(/[^a-z0-9_-]/gi, '_').toLowerCase();
      const res = await uploadBrandingLogo(safeKey, dataUrl);
      if (!isCurrent()) return;
      const next = { ...config, logo_key: res.logo_key };
      setConfig(next);
      void runPreview(next, previewTime);
    } catch (err) {
      if (isCurrent()) setError(err instanceof Error ? err.message : 'Logo upload failed.');
    } finally {
      if (isCurrent()) setUploadingLogo(false);
    }
  };

  const handleSaveProfile = async () => {
    setSavingProfile(true);
    setSavedNotice(null);
    setError(null);
    try {
      const saved = await saveBrandingProfile(selectedKey || 'custom', config);
      setProfiles((prev) => {
        const others = prev.filter((p) => p.key !== saved.key);
        return [...others, saved].sort((a, b) => a.label.localeCompare(b.label));
      });
      setSelectedKey(saved.key);
      setSavedNotice(`Saved "${saved.label}" locally.`);
      setTimeout(() => setSavedNotice(null), 2500);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Failed to save profile.');
    } finally {
      setSavingProfile(false);
    }
  };

  const handleApply = async () => {
    setError(null);
    try {
      setStarting(true);
      const rec = await applyBranding(clip.job_id, clip.filename, config);
      setRenderJob(rec);
      onQueued(rec.render_id);
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not start render.');
    } finally {
      setStarting(false);
    }
  };

  const isRendering = renderJob?.status === 'queued' || renderJob?.status === 'rendering';

  return (
    <div
      className="fixed inset-0 z-50 flex items-center justify-center bg-black/55 p-4 backdrop-blur-sm"
      onClick={(e) => {
        if (e.target === e.currentTarget) onClose();
      }}
    >
      <div
        role="dialog"
        aria-modal="true"
        aria-labelledby="brand-modal-title"
        className="flex max-h-[92vh] w-full max-w-4xl flex-col overflow-hidden rounded-2xl bg-white shadow-2xl"
      >
        <div className="flex items-center justify-between border-b border-zinc-200 px-5 py-3.5">
          <div className="flex items-center gap-2">
            <Stamp className="h-4 w-4 text-zinc-900" />
            <h2 id="brand-modal-title" className="text-base font-semibold text-zinc-900">
              Watermark &amp; Cinema Frame
            </h2>
            <span className="hidden truncate font-mono text-xs text-zinc-400 sm:inline">
              {clip.job_id}/{clip.filename}
            </span>
          </div>
          <button
            type="button"
            aria-label="Close branding modal"
            onClick={onClose}
            className="rounded-lg p-1 text-zinc-400 hover:bg-zinc-100 hover:text-zinc-700"
          >
            <X className="h-4 w-4" />
          </button>
        </div>

        <div className="grid flex-1 grid-cols-1 gap-5 overflow-y-auto p-5 md:grid-cols-[270px_1fr]">
          {/* Left column: live 9:16 composite preview */}
          <div className="flex flex-col gap-2.5">
            <div className="relative aspect-[9/16] w-full overflow-hidden rounded-xl border border-zinc-200 bg-black">
              {previewUrl ? (
                <img
                  src={previewUrl}
                  alt="Branding preview"
                  className="h-full w-full object-contain"
                />
              ) : (
                <div className="flex h-full items-center justify-center text-xs text-zinc-400">
                  {previewing ? 'Rendering preview…' : 'No preview yet'}
                </div>
              )}
              {previewing && (
                <div className="absolute inset-0 flex items-center justify-center bg-black/35">
                  <Loader2 className="h-6 w-6 animate-spin text-white" />
                </div>
              )}
            </div>
            <div className="flex items-center gap-2">
              <label htmlFor="brand-preview-t" className="text-[11px] text-zinc-500">
                Frame (s)
              </label>
              <input
                id="brand-preview-t"
                type="number"
                min={0}
                step={0.5}
                value={previewTime}
                onChange={(e) => setPreviewTime(Math.max(0, Number(e.target.value) || 0))}
                className="h-7 w-16 rounded border border-zinc-300 px-1.5 font-mono text-xs"
              />
              <button
                type="button"
                disabled={previewing}
                onClick={() => void runPreview(config, previewTime)}
                className="ml-auto inline-flex h-7 items-center gap-1 rounded-md border border-zinc-300 bg-white px-2.5 text-[11px] font-medium text-zinc-800 hover:bg-zinc-50 disabled:opacity-50"
              >
                <Eye className="h-3 w-3" />
                Preview
              </button>
            </div>
            {frameInfo && <p className="font-mono text-[10px] text-zinc-400">{frameInfo}</p>}
            <p className="text-[10px] text-zinc-400">
              Bottom ~320px stays clear for YouTube Shorts UI overlays.
            </p>
          </div>

          {/* Right column: controls */}
          <div className="space-y-4">
            <div className="flex flex-wrap items-center gap-2">
              <label htmlFor="brand-profile" className="text-xs font-medium text-zinc-700">
                Profile
              </label>
              <select
                id="brand-profile"
                value={selectedKey}
                onChange={(e) => handleSelectProfile(e.target.value)}
                className="h-8 flex-1 rounded-md border border-zinc-300 bg-white px-2 text-xs outline-none focus:border-zinc-900"
              >
                {profiles.map((p) => (
                  <option key={p.key} value={p.key}>
                    {p.label} ({p.mode === 'cinema_frame' ? 'Frame' : 'Watermark'})
                  </option>
                ))}
              </select>
              <button
                type="button"
                disabled={savingProfile || uploadingLogo}
                onClick={() => void handleSaveProfile()}
                className="inline-flex h-8 items-center gap-1 rounded-md border border-zinc-300 bg-white px-2.5 text-xs font-medium text-zinc-700 hover:bg-zinc-50 disabled:opacity-50"
              >
                <Save className="h-3.5 w-3.5" />
                Save
              </button>
            </div>
            {savedNotice && <p className="text-xs text-emerald-700">{savedNotice}</p>}

            {/* Mode selector */}
            <div className="space-y-1.5">
              <span className="text-xs font-medium text-zinc-700">Overlay mode</span>
              <div className="grid grid-cols-2 gap-1.5 rounded-lg bg-zinc-100 p-1 text-xs font-medium">
                {(
                  [
                    ['watermark', 'Corner watermark'],
                    ['cinema_frame', 'Cinema frame (9:16)'],
                  ] as [BrandingMode, string][]
                ).map(([m, label]) => (
                  <button
                    key={m}
                    type="button"
                    onClick={() => {
                      const next = { ...config, mode: m };
                      setConfig(next);
                      void runPreview(next, previewTime);
                    }}
                    className={`rounded-md py-1.5 transition-colors ${
                      config.mode === m
                        ? 'bg-white text-zinc-900 shadow-sm'
                        : 'text-zinc-500 hover:text-zinc-900'
                    }`}
                  >
                    {label}
                  </button>
                ))}
              </div>
            </div>

            {/* Logo upload */}
            <div className="space-y-2 rounded-xl border border-zinc-200 bg-zinc-50 p-3">
              <div className="flex flex-wrap items-center gap-3">
                {config.logo_key ? (
                  <img
                    src={brandingLogoUrl(config.logo_key)}
                    alt="Channel logo"
                    className="h-10 w-10 rounded-lg border border-zinc-200 bg-zinc-900 object-contain p-1"
                  />
                ) : (
                  <div className="flex h-10 w-10 items-center justify-center rounded-lg border border-dashed border-zinc-300 bg-white text-[10px] text-zinc-400">
                    Logo
                  </div>
                )}
                <label className="inline-flex h-8 cursor-pointer items-center gap-1.5 rounded-md border border-zinc-300 bg-white px-3 text-xs font-medium text-zinc-800 hover:bg-zinc-50">
                  {uploadingLogo ? (
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  ) : (
                    <Upload className="h-3.5 w-3.5" />
                  )}
                  Upload PNG / JPG
                  <input
                    type="file"
                    accept="image/png,image/jpeg,image/webp"
                    className="hidden"
                    onChange={(e) => void handleLogoFile(e.target.files?.[0] ?? null)}
                  />
                </label>
                {config.logo_key && (
                  <button
                    type="button"
                    onClick={() => {
                      const next = { ...config, logo_key: '' };
                      setConfig(next);
                      void runPreview(next, previewTime);
                    }}
                    className="text-xs text-zinc-500 hover:text-zinc-900"
                  >
                    Clear
                  </button>
                )}
              </div>
              <label className="inline-flex cursor-pointer items-center gap-2 text-xs text-zinc-600">
                <input
                  type="checkbox"
                  checked={config.remove_dark_bg}
                  onChange={(e) => setConfig({ ...config, remove_dark_bg: e.target.checked })}
                  className="h-3.5 w-3.5 rounded border-zinc-300"
                />
                Remove dark background (circular emblem key)
              </label>
            </div>

            {/* Common handle & accent color */}
            <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
              <div className="space-y-1">
                <label htmlFor="brand-handle" className="text-xs font-medium text-zinc-700">
                  Channel handle
                </label>
                <input
                  id="brand-handle"
                  type="text"
                  value={config.handle}
                  onChange={(e) => setConfig({ ...config, handle: e.target.value })}
                  placeholder="@YourChannel"
                  className="h-9 w-full rounded-lg border border-zinc-300 px-3 text-xs outline-none focus:border-zinc-900"
                />
              </div>
              <div className="space-y-1">
                <label htmlFor="brand-accent" className="text-xs font-medium text-zinc-700">
                  Accent color
                </label>
                <div className="flex items-center gap-1.5">
                  <input
                    id="brand-accent"
                    type="color"
                    value={config.accent_hex}
                    onChange={(e) => setConfig({ ...config, accent_hex: e.target.value })}
                    className="h-9 w-10 cursor-pointer rounded border border-zinc-300 bg-white p-0.5"
                  />
                  {ACCENT_SWATCHES.map((sw) => (
                    <button
                      key={sw.accent}
                      type="button"
                      title={sw.label}
                      onClick={() =>
                        setConfig({ ...config, accent_hex: sw.accent, glow_hex: sw.glow })
                      }
                      className={`h-6 w-6 rounded-full border ${
                        config.accent_hex.toLowerCase() === sw.accent.toLowerCase()
                          ? 'ring-2 ring-zinc-900 ring-offset-1'
                          : 'border-zinc-300'
                      }`}
                      style={{ backgroundColor: sw.accent }}
                    />
                  ))}
                </div>
              </div>
            </div>

            {config.mode === 'watermark' ? (
              <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
                <div className="space-y-1">
                  <label htmlFor="brand-pos" className="text-xs font-medium text-zinc-700">
                    Position
                  </label>
                  <select
                    id="brand-pos"
                    value={config.position}
                    onChange={(e) =>
                      setConfig({ ...config, position: e.target.value as WatermarkPosition })
                    }
                    className="h-9 w-full rounded-lg border border-zinc-300 bg-white px-2 text-xs"
                  >
                    {POSITIONS.map((p) => (
                      <option key={p.value} value={p.value}>
                        {p.label}
                      </option>
                    ))}
                  </select>
                </div>
                <div className="space-y-1">
                  <label htmlFor="brand-scale" className="text-xs font-medium text-zinc-700">
                    Logo size ({config.scale_pct}%)
                  </label>
                  <input
                    id="brand-scale"
                    type="range"
                    min={6}
                    max={30}
                    value={config.scale_pct}
                    onChange={(e) => setConfig({ ...config, scale_pct: Number(e.target.value) })}
                    className="mt-2 w-full"
                  />
                </div>
                <div className="space-y-1">
                  <label htmlFor="brand-opacity" className="text-xs font-medium text-zinc-700">
                    Opacity ({config.opacity_pct}%)
                  </label>
                  <input
                    id="brand-opacity"
                    type="range"
                    min={15}
                    max={100}
                    value={config.opacity_pct}
                    onChange={(e) => setConfig({ ...config, opacity_pct: Number(e.target.value) })}
                    className="mt-2 w-full"
                  />
                </div>
              </div>
            ) : (
              <div className="space-y-3">
                <div className="grid grid-cols-1 gap-3 sm:grid-cols-2">
                  <div className="space-y-1">
                    <label htmlFor="brand-wordmark" className="text-xs font-medium text-zinc-700">
                      Top wordmark
                    </label>
                    <input
                      id="brand-wordmark"
                      type="text"
                      value={config.wordmark}
                      onChange={(e) => setConfig({ ...config, wordmark: e.target.value })}
                      placeholder="BRAND NAME"
                      className="h-9 w-full rounded-lg border border-zinc-300 px-3 text-xs outline-none focus:border-zinc-900"
                    />
                  </div>
                  <div className="space-y-1">
                    <label htmlFor="brand-kicker" className="text-xs font-medium text-zinc-700">
                      Series / episode kicker
                    </label>
                    <input
                      id="brand-kicker"
                      type="text"
                      value={config.kicker}
                      onChange={(e) => setConfig({ ...config, kicker: e.target.value })}
                      placeholder="SERIES  ·  EP 54"
                      className="h-9 w-full rounded-lg border border-zinc-300 px-3 text-xs outline-none focus:border-zinc-900"
                    />
                  </div>
                </div>
                <div className="space-y-1">
                  <label htmlFor="brand-headline" className="text-xs font-medium text-zinc-700">
                    Headline
                  </label>
                  <input
                    id="brand-headline"
                    type="text"
                    value={config.title}
                    onChange={(e) => setConfig({ ...config, title: e.target.value })}
                    placeholder="DRAMATIC MOMENT"
                    className="h-9 w-full rounded-lg border border-zinc-300 px-3 text-xs outline-none focus:border-zinc-900"
                  />
                </div>
                <div className="space-y-3">
                  <div className="space-y-1">
                    <label htmlFor="brand-subtitle" className="text-xs font-medium text-zinc-700">
                      Italic subtitle
                    </label>
                    <input
                      id="brand-subtitle"
                      type="text"
                      value={config.subtitle}
                      onChange={(e) => setConfig({ ...config, subtitle: e.target.value })}
                      placeholder="Scene subtitle"
                      className="h-9 w-full rounded-lg border border-zinc-300 px-3 text-xs outline-none focus:border-zinc-900"
                    />
                  </div>
                  <div className="space-y-1">
                    <label htmlFor="brand-tagline" className="text-xs font-medium text-zinc-700">
                      Bottom tagline
                    </label>
                    <input
                      id="brand-tagline"
                      type="text"
                      value={config.tagline}
                      onChange={(e) => setConfig({ ...config, tagline: e.target.value })}
                      placeholder="SHORTS  ·  HIGHLIGHTS"
                      className="h-9 w-full rounded-lg border border-zinc-300 px-3 text-xs outline-none focus:border-zinc-900"
                    />
                  </div>
                </div>
              </div>
            )}

            {error && <p className="rounded-lg bg-red-50 px-3 py-2 text-xs text-red-700">{error}</p>}

            {renderJob && (
              <div
                className={`rounded-lg border px-3 py-2 text-xs ${
                  renderJob.status === 'completed'
                    ? 'border-emerald-200 bg-emerald-50 text-emerald-800'
                    : renderJob.status === 'failed'
                      ? 'border-red-200 bg-red-50 text-red-700'
                      : 'border-zinc-200 bg-zinc-50 text-zinc-700'
                }`}
              >
                {isRendering && (
                  <span className="inline-flex items-center gap-2 font-medium">
                    <Loader2 className="h-3.5 w-3.5 animate-spin" />
                    Rendering {renderJob.output_filename} with FFmpeg…
                  </span>
                )}
                {renderJob.status === 'completed' && (
                  <span className="inline-flex items-center gap-1.5 font-medium">
                    <CheckCircle2 className="h-3.5 w-3.5" />
                    Saved non-destructively as <code className="font-mono">{renderJob.output_filename}</code> (added to Saved jobs).
                  </span>
                )}
                {renderJob.status === 'failed' && <span>{renderJob.error ?? 'Render failed'}</span>}
              </div>
            )}

            {lost && <p className="text-xs text-amber-800">Connection lost. {lost} <button onClick={retry}>Reconnect</button></p>}
            <div className="flex items-center justify-end gap-2 border-t border-zinc-200 pt-3">
              <button
                type="button"
                onClick={onClose}
                className="h-9 rounded-lg border border-zinc-200 px-4 text-xs font-medium text-zinc-700 hover:bg-zinc-50"
              >
                {isRendering ? 'Close' : renderJob?.status === 'completed' ? 'Done' : 'Cancel'}
              </button>
              <button
                type="button"
                disabled={isRendering || starting || uploadingLogo || previewing}
                onClick={() => void handleApply()}
                className="inline-flex h-9 items-center gap-1.5 rounded-lg bg-zinc-900 px-4 text-xs font-medium text-white hover:bg-zinc-800 disabled:opacity-50"
              >
                {isRendering ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Stamp className="h-3.5 w-3.5" />
                )}
                {isRendering ? 'Rendering…' : 'Apply & render copy'}
              </button>
            </div>
          </div>
        </div>
      </div>
    </div>
  );
}
