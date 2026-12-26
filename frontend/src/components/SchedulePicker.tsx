import { AlertTriangle, Loader2 } from 'lucide-react';
import { useChannelSchedule } from '@/hooks/useChannelSchedule';
import { formatWhen, nextSlotDate, toLocalInputValue } from '@/publishing';
import type { YouTubePrivacy } from '@/types';

type Mode = 'schedule' | YouTubePrivacy;

interface Props {
  channelId: string;
  mode: Mode;
  setMode: (value: Mode) => void;
  scheduleAt: string;
  setScheduleAt: (value: string) => void;
  tzLabel: string;
}

export function SchedulePicker({ channelId, mode, setMode, scheduleAt, setScheduleAt, tzLabel }: Props) {
  const { scheduleData, scheduleLoading, scheduleError } = useChannelSchedule(channelId, mode, scheduleAt);
  return (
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
                {formatWhen(scheduleData.suggested_publish_at)}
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
                  Schedule · {scheduleData.published_today.length} published today,{' '}
                  {scheduleData.scheduled.length} upcoming or reserved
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
                            {formatWhen(slot.publish_at)}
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
  );
}
