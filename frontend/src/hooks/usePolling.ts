import { pollSequentially } from '../poll';
import { useCallback, useEffect, useRef, useState } from 'react';

// A new key cancels the previous request. Wait for each response before scheduling another.
export function usePolling<T>(
  key: string | null,
  load: (signal: AbortSignal) => Promise<T>,
  receive: (result: T) => boolean,
  delay = 3000,
) {
  const actions = useRef({ load, receive });
  useEffect(() => { actions.current = { load, receive }; }, [load, receive]);
  const [lost, setLost] = useState<string | null>(null);
  const [revision, setRevision] = useState(0);
  const retry = useCallback(() => setRevision((n) => n + 1), []);

  useEffect(() => {
    setLost(null);
    if (!key) return;
    return pollSequentially(
      (signal) => actions.current.load(signal),
      (result: T) => actions.current.receive(result),
      setLost,
      delay,
    );
  }, [key, revision, delay]);

  return { lost, retry };
}
