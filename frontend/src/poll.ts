/** Run one cancellable request at a time with bounded exponential backoff. */
export function pollSequentially<T>(
  load: (signal: AbortSignal) => Promise<T>,
  receive: (result: T) => boolean,
  lost: (message: string) => void,
  delay: number,
) {
  let timer: ReturnType<typeof setTimeout>;
  let cancelled = false;
  let controller: AbortController;
  let failures = 0;

  async function poll() {
    controller = new AbortController();
    const timeout = setTimeout(() => controller.abort(), 15000);
    try {
      const value = await load(controller.signal);
      if (cancelled || !receive(value)) return;
      failures = 0;
    } catch (err) {
      if (cancelled) return;
      if (++failures >= 4) {
        lost(err instanceof Error ? err.message : 'Server unavailable');
        return;
      }
    } finally {
      clearTimeout(timeout);
    }
    timer = setTimeout(poll, delay * 2 ** Math.max(0, failures - 1));
  }
  void poll();
  return () => {
    cancelled = true;
    controller.abort();
    clearTimeout(timer);
  };
}
