import { useCallback, useEffect, useRef } from 'react';

// Keep only the newest result when options change, a modal closes, or requests overlap.
export function useLatestRequest() {
  const version = useRef(0);
  const invalidate = useCallback(() => { version.current += 1; }, []);
  useEffect(() => invalidate, [invalidate]);
  const begin = useCallback(() => {
    invalidate();
    const current = version.current;
    return () => version.current === current;
  }, [invalidate]);
  return { begin, invalidate };
}
