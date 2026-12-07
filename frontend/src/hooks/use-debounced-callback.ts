import { useCallback, useEffect, useRef } from "react";

/**
 * Appel différé : seul le dernier appel d'une rafale est exécuté. La fonction exécutée est toujours la plus récente
 * (un appel différé ne doit pas écraser des filtres changés entre-temps) ; l'attente est abandonnée au démontage.
 */
export function useDebouncedCallback<Args extends unknown[]>(callback: (...args: Args) => void, delay: number) {
  const latest = useRef(callback);
  latest.current = callback;
  const timer = useRef<ReturnType<typeof setTimeout>>();

  const cancel = useCallback(() => clearTimeout(timer.current), []);
  const run = useCallback(
    (...args: Args) => {
      clearTimeout(timer.current);
      timer.current = setTimeout(() => latest.current(...args), delay);
    },
    [delay],
  );
  useEffect(() => cancel, [cancel]);

  return { run, cancel };
}
