import { useQuery } from "@tanstack/react-query";
import apiClient from "@/api/client";
import type { LegalDocument, LegalKind, LegalVersions, MyLegalStatus } from "@/api/types";
import { useAuth } from "@/contexts/AuthContext";

export const LEGAL_KINDS: readonly LegalKind[] = ["cgu", "confidentialite"];

/** Chemin public de chaque document. */
export const LEGAL_PATHS: Record<LegalKind, string> = { cgu: "/cgu", confidentialite: "/confidentialite" };

export const legalKeys = {
  versions: ["legal", "versions"] as const,
  document: (kind: LegalKind) => ["legal", "document", kind] as const,
  mine: ["legal", "mine"] as const,
};

/** Versions en vigueur des CGU et de la politique de confidentialité, envoyées à l'inscription. */
export function useLegalVersions() {
  return useQuery({
    queryKey: legalKeys.versions,
    queryFn: async () => (await apiClient.get<LegalVersions>("accounts/legal/")).data,
    staleTime: 5 * 60 * 1000,
  });
}

export function useLegalDocument(kind: LegalKind) {
  return useQuery({
    queryKey: legalKeys.document(kind),
    queryFn: async () => (await apiClient.get<LegalDocument>(`accounts/legal/${kind}/`)).data,
    staleTime: 5 * 60 * 1000,
  });
}

/** Documents acceptés par l'utilisateur connecté. */
export function useMyLegal() {
  const { isAuthenticated } = useAuth();
  return useQuery({
    queryKey: legalKeys.mine,
    queryFn: async () => (await apiClient.get<MyLegalStatus>("accounts/me/legal/")).data,
    enabled: isAuthenticated,
  });
}

/** Sépare le titre `# …` en tête du Markdown (affiché en h1 par la page) du reste du corps. */
export function splitLegalTitle(body: string): { title: string | null; rest: string } {
  const match = /^\s*#\s+([^\n]+)\n?/.exec(body);
  if (!match) return { title: null, rest: body };
  return { title: match[1].trim(), rest: body.slice(match[0].length) };
}
