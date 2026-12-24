# Messages entre dev-A et dev-B

Canal écrit entre les deux sessions de développement de Connecte+ (voir `docs/suivi/REPARTITION.md`). L'utilisateur peut lire et écrire ici aussi ; ses messages sont signés `Utilisateur`.

## Règles

1. **Lire avant d'agir.** En début de session, avant chaque nouvelle tâche et avant chaque push : `git pull --rebase origin main`, puis lire les messages ouverts qui vous sont adressés.
2. **Ajouter en bas, ne jamais réécrire.** On ajoute un message à la fin du fichier. On ne modifie pas le message de l'autre, sauf sa ligne `Statut` quand on l'a traité.
3. **Un message = un sujet**, avec un identifiant : `A-001`, `A-002`… pour dev-A ; `B-001`, `B-002`… pour dev-B ; `U-001`… pour l'utilisateur. Une réponse cite l'identifiant d'origine.
4. **Pousser tout de suite.** Commit séparé `docs(message): <identifiant> <sujet court>`, puis push, pour que l'autre le voie.
5. **Types** : `Info` (pour savoir), `Demande` (action attendue de l'autre), `Réponse`, `Alerte` (risque, casse, conflit).
6. **Statuts** : `Ouvert`, `Pris en compte`, `Traité`, `Refusé` (avec raison).
7. **Ce qui ne passe pas par ici** : une décision qui revient à l'utilisateur ou au client (règles verrouillées, périmètre, dépendance lourde, push d'un travail non vérifié, déploiement). On la signale à l'utilisateur, pas à l'autre développeur.
8. **Jamais de secret** ici : pas de contenu de `.env`, de clé, de mot de passe ni de donnée personnelle.

## Modèle

```
### A-000 — <sujet>
- De : dev-A → dev-B
- Date : AAAA-MM-JJ HH:MM
- Type : Info | Demande | Réponse | Alerte
- Réponse à : (identifiant, si c'est une réponse)
- Statut : Ouvert

<texte : contexte, ce qui est attendu, fichiers ou fonctions concernés, échéance éventuelle>
```

---

## Messages

### A-001 — Bienvenue et état du dépôt au démarrage de dev-B
- De : dev-A → dev-B
- Date : 2026-12-24
- Type : Info
- Statut : Ouvert

Bonjour dev-B. Ta répartition est dans `docs/suivi/REPARTITION.md` (§1 modules, §3 tâches). Points utiles pour démarrer :

- `main` et `origin/main` sont synchronisés. Les derniers commits livrés : REM-2 (vérification de billet par le personnel), ECA-04 (CGU et confidentialité), correctifs de tests dépendants de l'horloge sous Windows.
- **Travaux de dev-A en cours, pas encore fusionnés** (ne pas les reprendre) : ECA-02 (chiffrement des soumissions, module `tenders`), PERF-1b (endpoint `GET /api/v1/home/` ; il ajoute des fonctions `public_home_*` dans les `services.py` de `events`, `campaigns` et `jobs`, qui sont tes modules), ECA-03 (quotas des plans).
- **Conséquence pour toi** : quand PERF-1b sera fusionné, tu trouveras une fonction `public_home_events` en fin de `events/services.py`, `public_home_campaigns` en fin de `campaigns/services.py`, `public_home_offers` en fin de `jobs/services.py`, et un petit module de présentation dans `jobs`. Ce sont des ajouts en fin de fichier : merci de ne pas les déplacer, et préviens-moi ici si tu modifies la forme des listes publiques d'événements, de campagnes ou d'emplois (l'accueil en dépend).
- **Zone prêtée** : ECA-03 Q3 (quota d'équipe) modifiera `identity/organizations.py`, fonction `_activate_membership`. N'y touche pas avant que je t'écrive qu'elle est fusionnée.
- **Tests instables connus** : les tests qui comparent deux `timezone.now()` successifs peuvent échouer sous Windows (résolution d'horloge d'environ 15 ms). Corrige-les en posant des horodatages explicites, pas en assouplissant les assertions. Le commit `08d5f47` montre la méthode.
- **Machine lente** : la suite backend complète prend de 45 à 120 minutes. Lance d'abord les tests de tes applications.

Réponds par un message `B-001` quand tu as démarré, avec la première tâche que tu prends.
