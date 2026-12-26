import { Check, Copy, Loader2, RefreshCw, X, Youtube } from 'lucide-react';
import { useState } from 'react';
import type { YouTubeStatus } from '@/types';

interface YouTubeBarProps {
  status: YouTubeStatus | null;
  connectingKey: string | null;
  onToggleSetup: () => void;
  onConnect: (clientKey?: string) => void;
  onDisconnect: (channelId: string) => void;
}

export function YouTubeBar({
  status,
  connectingKey,
  onToggleSetup,
  onConnect,
  onDisconnect,
}: YouTubeBarProps) {
  const channels = status?.channels ?? [];
  const clients = status?.clients ?? [];
  const configured = status?.configured ?? false;
  const connectedKeys = new Set(channels.map((c) => c.client_key).filter(Boolean));
  const pendingClients = clients.filter((cl) => !connectedKeys.has(cl.key));

  return (
    <div className="flex flex-wrap items-center justify-start gap-2 md:justify-end">
      {channels.map((ch) => (
        <div
          key={ch.id}
          className="flex items-center gap-2 rounded-full border border-zinc-200 bg-white py-1 pl-1.5 pr-2.5 text-xs shadow-sm"
        >
          {ch.thumbnail_url ? (
            <img
              src={ch.thumbnail_url}
              alt={ch.title}
              className="h-5 w-5 rounded-full object-cover"
            />
          ) : (
            <Youtube className="h-4 w-4 text-red-600" />
          )}
          <span className="font-medium text-zinc-900">{ch.title}</span>
          {ch.custom_url && <span className="text-zinc-400">{ch.custom_url}</span>}
          <button
            type="button"
            aria-label={`Disconnect ${ch.title}`}
            onClick={() => onDisconnect(ch.id)}
            title={`Disconnect ${ch.title}`}
            className="ml-0.5 rounded-full p-0.5 text-zinc-400 transition-colors hover:bg-zinc-100 hover:text-zinc-700"
          >
            <X className="h-3 w-3" />
          </button>
        </div>
      ))}

      {!configured ? (
        <button
          type="button"
          onClick={onToggleSetup}
          className="inline-flex h-8 items-center gap-1.5 rounded-full border border-zinc-300 bg-white px-3 text-xs font-medium text-zinc-900 shadow-sm transition-colors hover:bg-zinc-50"
        >
          <Youtube className="h-3.5 w-3.5 text-red-600" />
          Connect YouTube
        </button>
      ) : pendingClients.length > 0 ? (
        pendingClients.map((cl) => {
          const isBusy = connectingKey === cl.key;
          const label = clients.length > 1 ? `Connect ${cl.label}` : 'Connect YouTube';
          return (
            <button
              key={cl.key}
              type="button"
              disabled={connectingKey !== null}
              onClick={() => onConnect(cl.key)}
              className="inline-flex h-8 items-center gap-1.5 rounded-full border border-zinc-300 bg-white px-3 text-xs font-medium text-zinc-900 shadow-sm transition-colors hover:bg-zinc-50 disabled:opacity-50"
            >
              {isBusy ? (
                <Loader2 className="h-3.5 w-3.5 animate-spin" />
              ) : (
                <Youtube className="h-3.5 w-3.5 text-red-600" />
              )}
              {label}
            </button>
          );
        })
      ) : (
        <button
          type="button"
          disabled={connectingKey !== null}
          onClick={() => onConnect(clients[0]?.key)}
          className="inline-flex h-8 items-center gap-1.5 rounded-full border border-zinc-300 bg-white px-3 text-xs font-medium text-zinc-900 shadow-sm transition-colors hover:bg-zinc-50 disabled:opacity-50"
        >
          {connectingKey !== null ? (
            <Loader2 className="h-3.5 w-3.5 animate-spin" />
          ) : (
            <Youtube className="h-3.5 w-3.5 text-red-600" />
          )}
          Add channel
        </button>
      )}
    </div>
  );
}

interface YouTubeSetupPanelProps {
  status: YouTubeStatus;
  onRefresh: () => void;
  onClose: () => void;
}

export function YouTubeSetupPanel({ status, onRefresh, onClose }: YouTubeSetupPanelProps) {
  const [copied, setCopied] = useState(false);

  const copyRedirect = async () => {
    try {
      await navigator.clipboard.writeText(status.redirect_uri);
      setCopied(true);
      setTimeout(() => setCopied(false), 1800);
    } catch {
      // ignore clipboard errors
    }
  };

  return (
    <div className="mb-6 rounded-xl border border-amber-200 bg-amber-50/70 p-4 text-xs leading-relaxed text-zinc-700">
      <div className="mb-2 flex items-center justify-between gap-2">
        <p className="font-semibold text-zinc-900">One-time YouTube OAuth setup</p>
        <div className="flex items-center gap-1.5">
          <button
            type="button"
            onClick={onRefresh}
            className="inline-flex items-center gap-1 rounded-md border border-amber-300 bg-white px-2.5 py-1 text-[11px] font-medium text-zinc-800 hover:bg-amber-50"
          >
            <RefreshCw className="h-3 w-3" />
            Re-check
          </button>
          <button
            type="button"
            aria-label="Hide setup instructions"
            onClick={onClose}
            className="rounded-md p-1 text-zinc-500 hover:bg-amber-100 hover:text-zinc-800"
          >
            <X className="h-3.5 w-3.5" />
          </button>
        </div>
      </div>
      <ol className="list-decimal space-y-1.5 pl-4">
        <li>
          In Google Cloud Console, enable <strong>YouTube Data API v3</strong> and create an{' '}
          <strong>OAuth Client ID</strong> (Web application).
        </li>
        <li className="space-y-1">
          <span>Add this Authorized Redirect URI:</span>
          <div className="flex flex-wrap items-center gap-1.5">
            <code className="rounded bg-white px-2 py-0.5 font-mono text-[11px] text-zinc-900 ring-1 ring-amber-200">
              {status.redirect_uri}
            </code>
            <button
              type="button"
              onClick={() => void copyRedirect()}
              className="inline-flex items-center gap-1 rounded bg-white px-2 py-0.5 text-[11px] font-medium text-zinc-700 ring-1 ring-amber-200 hover:bg-zinc-50"
            >
              {copied ? <Check className="h-3 w-3 text-emerald-600" /> : <Copy className="h-3 w-3" />}
              {copied ? 'Copied' : 'Copy'}
            </button>
          </div>
        </li>
        <li>
          Download the JSON file and save it to{' '}
          <code className="rounded bg-white px-1.5 py-0.5 font-mono text-[11px] text-zinc-900 ring-1 ring-amber-200">
            {status.secrets_file_path}
          </code>{' '}
          (or set <code className="font-mono text-[11px]">YOUTUBE_CLIENT_ID</code> &amp;{' '}
          <code className="font-mono text-[11px]">YOUTUBE_CLIENT_SECRET</code> in{' '}
          <code className="font-mono text-[11px]">.env</code>), then click <strong>Re-check</strong>.
        </li>
      </ol>
    </div>
  );
}
