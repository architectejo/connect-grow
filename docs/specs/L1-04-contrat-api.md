# L1-04 — Contrat API : profil public d'un vendeur (amendement L1-04-B)

`GET /api/v1/marketplace/sellers/<user|provider|organization>/<id>/` — public, lecture seule, 404 uniforme pour un contexte inconnu ou non public (inchangé).

Champs existants inchangés : `context_type`, `context_id`, `display_name`, `photo`, `description`, `org_type`, `verified_claims`, `verification_summary`, `member_since`, `seller_rating`, `active_offers_count`.

## Champs ajoutés (toujours présents, `null` si non applicables)

| Champ | Type | Organisation | Prestataire | Personnel |
|---|---|---|---|---|
| `city_id` | UUID ou null | ville de l'organisation | null (le profil n'en porte pas) | null |
| `commune_id` | UUID ou null | commune | null | null |
| `category` | `{id, name, slug}` ou null | catégorie principale (la première liée) | idem | null |
| `followers_count` | entier ou null | nombre d'abonnés (service `follows`) | idem | null |
| `member_since_year` | entier | année de création | idem | année d'inscription |

`active_offers_count` et `member_since` (date complète) existaient déjà.

## Non fournis
- **Horaires d'ouverture et zone de service** : aucun champ n'existe dans les modèles ; non créés (hors périmètre, à décider).
- Aucune adresse exacte, position GPS, téléphone, e-mail, pièce, ni score de confiance (règles 4 et 10).
