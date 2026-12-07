import { useRef } from "react";
import { useMutation } from "@tanstack/react-query";
import apiClient from "@/api/client";
import type { Uuid } from "@/api/types";
import { keepsIdempotencyKey, newIdempotencyKey } from "@/lib/billing";

interface PaidMutationOptions<TResult> {
  /** Après une réponse reçue (création ou rejeu) : invalider les lectures concernées. */
  onDone?: (result: TResult) => void;
  /** Après un refus : le serveur a pu changer d'avis (campagne close, abonnement déjà ouvert…). */
  onRefused?: (error: unknown) => void;
}

/**
 * Geste payant (don, souscription, renouvellement). Une clé d'idempotence par intention (corps identique) : conservée tant que
 * l'issue est inconnue (réseau coupé, 429, 5xx) pour rejouer sans double débit ; abandonnée après une réponse définitive.
 * Le corps (qui porte le numéro) ne vit qu'en mémoire du composant ; `gcTime: 0` retire la mutation du cache à la sortie de
 * l'écran. Jamais de relance automatique ni de mise en file hors ligne (`networkMode: "always"`, `retry: false`).
 * Le client n'annonce jamais « payé » : il relit l'objet jusqu'à ce que le serveur le confirme (règle 7).
 */
export function usePaidMutation<TBody, TResult extends { id: Uuid }>(url: string, options: PaidMutationOptions<TResult> = {}) {
  const intent = useRef<{ fingerprint: string; key: string } | null>(null);

  return useMutation({
    networkMode: "always",
    retry: false,
    gcTime: 0,
    mutationFn: async (body: TBody) => {
      const fingerprint = JSON.stringify([url, body]);
      if (intent.current?.fingerprint !== fingerprint) intent.current = { fingerprint, key: newIdempotencyKey() };
      return (await apiClient.post<TResult>(url, body ?? {}, { headers: { "Idempotency-Key": intent.current.key } })).data;
    },
    onSuccess: (result) => {
      intent.current = null;
      options.onDone?.(result);
    },
    onError: (error) => {
      if (!keepsIdempotencyKey(error)) intent.current = null;
      options.onRefused?.(error);
    },
  });
}
