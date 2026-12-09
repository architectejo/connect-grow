const UUID_RE = /^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$/i;

/** Un identifiant d'organisation lu dans l'URL est-il un UUID ? Le serveur répond 400 sinon. */
export const isUuid = (value: string | null | undefined): value is string => !!value && UUID_RE.test(value);

/** Filtre d'organisation de l'URL : `?organization=` (DEMO-3) ou l'ancien alias `?organization_id=`. */
export const organizationFromSearch = (params: URLSearchParams): string => params.get("organization") ?? params.get("organization_id") ?? "";
