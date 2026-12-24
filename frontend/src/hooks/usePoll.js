import { useEffect, useRef } from 'react';

// Önceki istek bitmeden yenisi gitmez; sekme gizliyken yoklama durur, dönünce hemen yenilenir
export function usePoll(fn, ms) {
  const latest = useRef(fn);
  latest.current = fn;
  useEffect(() => {
    let timer;
    let busy = false;
    let stopped = false;
    const run = async () => {
      clearTimeout(timer);
      if (busy || document.hidden) return;
      busy = true;
      try {
        await latest.current();
      } catch {
        /* hatayı çağıran gösterir */
      }
      busy = false;
      if (!stopped) timer = setTimeout(run, ms);
    };
    run();
    document.addEventListener('visibilitychange', run);
    return () => {
      stopped = true;
      clearTimeout(timer);
      document.removeEventListener('visibilitychange', run);
    };
  }, [ms]);
}
