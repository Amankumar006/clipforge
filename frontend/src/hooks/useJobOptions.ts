import { useEffect, useState } from 'react';
import { getJobDefaults, type Framing, type JobOptions } from '@/api';

export function useJobOptions() {
  const [captions, setCaptions] = useState<boolean>();
  const [framing, setFraming] = useState<Framing>();
  const [names, setNames] = useState('');
  const [corrections, setCorrections] = useState('');
  useEffect(() => {
    void getJobDefaults().then((defaults) => {
      setCaptions((prev) => prev ?? defaults.captions);
      setFraming((prev) => prev ?? defaults.framing);
    }).catch(() => undefined);
  }, []);

  function options(): JobOptions {
    const replacements: Record<string, string> = {};
    for (const line of corrections.split('\n').filter((v) => v.trim())) {
      const [from, ...rest] = line.split('=');
      const to = rest.join('=').trim();
      if (!from.trim() || !to) throw new Error('Use one original = replacement pair per line.');
      replacements[from.trim()] = to;
    }
    return {
      captions, framing, caption_corrections: replacements,
      prompt_names: names.split(',').map((v) => v.trim()).filter(Boolean),
    };
  }

  return { captions, setCaptions, framing, setFraming, names, setNames, corrections, setCorrections, options };
}
