import { useMutation } from "@tanstack/react-query";
import { downloadPrivatePdf } from "@/lib/recruitment";

/**
 * Téléchargement d'un PDF privé (CV, document de soumission, billets) avec le jeton. Jamais mis en cache (réseau seul),
 * jamais relancé automatiquement, jamais conservé en mémoire : seul le succès ou l'échec est connu.
 */
export function usePrivateDownload() {
  return useMutation({
    networkMode: "always",
    retry: false,
    gcTime: 0,
    mutationFn: ({ url, filename }: { url: string; filename: string }) => downloadPrivatePdf(url, filename),
  });
}
