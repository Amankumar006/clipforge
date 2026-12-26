import { useEffect, useState } from 'react';
import { getYouTubeChannelSchedule } from '@/api';
import type { YouTubeChannelScheduleResponse } from '@/types';

export function useChannelSchedule(channelId: string, mode: string, scheduleAt: string) {
  const [scheduleData, setScheduleData] = useState<YouTubeChannelScheduleResponse | null>(null);
  const [scheduleLoading, setScheduleLoading] = useState(false);
  const [scheduleError, setScheduleError] = useState<string | null>(null);
  const tzOffsetMinutes = -(new Date(scheduleAt).getTimezoneOffset() || 0);
  useEffect(() => {
    setScheduleLoading(false);
    setScheduleData(null);
    if (!channelId || mode !== 'schedule') {
      setScheduleError(null);
      return;
    }
    const parsed = new Date(scheduleAt);
    const candidateIso = !Number.isNaN(parsed.getTime()) ? parsed.toISOString() : null;
    const controller = new AbortController();
    let active = true;
    const timer = setTimeout(() => {
      setScheduleLoading(true);
      setScheduleError(null);
      void getYouTubeChannelSchedule(channelId, {
        signal: controller.signal,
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
      controller.abort();
      clearTimeout(timer);
    };
  }, [channelId, mode, scheduleAt, tzOffsetMinutes]);
  return { scheduleData, scheduleLoading, scheduleError };
}
