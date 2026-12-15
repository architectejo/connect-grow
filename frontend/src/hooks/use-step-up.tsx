import { useCallback, useEffect, useRef, useState, type ReactNode } from "react";
import { StepUpDialog } from "@/components/backoffice/StepUpDialog";
import { isStepUpRequired } from "@/lib/backoffice";

interface Pending {
  resolve: () => void;
  reject: (error: unknown) => void;
}

/**
 * Exécute une action sensible ; si le serveur répond « seconde authentification requise », ouvre le dialogue
 * « Confirmez votre identité » puis rejoue l'action une seule fois. Annulation : la promesse est rejetée avec `STEP_UP_CANCELLED`.
 * Aucune permission n'est décidée ici : le serveur reste seul juge.
 */
export const STEP_UP_CANCELLED = Symbol("step-up-cancelled");

export function useStepUp(): { run: <T>(action: () => Promise<T>) => Promise<T>; dialog: ReactNode } {
  const [open, setOpen] = useState(false);
  const pending = useRef<Pending | null>(null);

  // Démontage avec un dialogue ouvert : la promesse en attente est rejetée (jamais laissée pendante).
  useEffect(
    () => () => {
      const current = pending.current;
      pending.current = null;
      current?.reject(STEP_UP_CANCELLED);
    },
    [],
  );

  const ask = useCallback(
    () =>
      new Promise<void>((resolve, reject) => {
        pending.current = { resolve, reject };
        setOpen(true);
      }),
    [],
  );

  const run = useCallback(
    async <T,>(action: () => Promise<T>): Promise<T> => {
      try {
        return await action();
      } catch (error) {
        if (!isStepUpRequired(error)) throw error;
        await ask();
        return action();
      }
    },
    [ask],
  );

  const settle = (confirmed: boolean) => {
    const current = pending.current;
    pending.current = null;
    setOpen(false);
    if (confirmed) current?.resolve();
    else current?.reject(STEP_UP_CANCELLED);
  };

  const dialog = <StepUpDialog open={open} onConfirmed={() => settle(true)} onCancel={() => settle(false)} />;
  return { run, dialog };
}
