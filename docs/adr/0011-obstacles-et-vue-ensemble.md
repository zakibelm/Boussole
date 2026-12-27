# ADR 0011 : obstacles et vue d'ensemble

- **Statut :** proposé, à valider à la fusion par Zakaria Belmeddah
- **Date :** 2026-12-27

## Contexte

Z12 PM dit si une tâche est en retard, mais pas ce qui la bloque, ni chez qui, ni depuis
quand. La page Projets liste les projets sans dire lequel a besoin d'aide.

## Décision

1. **Un obstacle a un seul détenteur à la fois** : celui dont on attend l'action, avec le
   nombre de jours chez lui. Il peut être transmis, ou retourné à l'expéditeur avec une raison.
2. **La personne bloquée confirme la fin.** Le détenteur annonce « débloqué »; l'obstacle
   passe alors « à confirmer ». Un chef de projet ou le PMO peut confirmer à sa place, mais
   doit écrire comment il le sait.
3. **L'histoire ne se réécrit pas** : une correction est une nouvelle étape. Chaque écriture
   passe par le portail d'action (`update_obstacle`) et le journal signé, qui garde l'étape
   et l'identifiant, jamais le texte saisi.
4. **Deux personnes en même temps** : la seconde est avertie et son texte est conservé.
5. **L'état d'un projet est calculé et donne sa raison.** Première règle vraie : bloqué
   (un obstacle arrête le travail), en retard (tâche ou livrable), à surveiller (obstacle,
   risque critique ou budget dépassé), données manquantes, va bien.
6. **Une donnée absente s'affiche « manquant »**, jamais zéro.
7. **Urgent** : décisions en attente, et obstacles qui arrêtent le travail, dont la date est
   dépassée, ou qui sont depuis 7 jours chez le même détenteur (`LONG_WAIT_DAYS`).

## Conséquences

- Deux tables (`obstacles`, `obstacle_events`), migration 0005. En production (SQLite), elles
  sont créées au démarrage; aucune table existante n'est modifiée.
- Nouveau rôle possible dans `BOUSSOLE_ROLES` : `team_member`, qui n'écrit que des obstacles.
- La personne bloquée est reconnue par son nom de compte : le saisir exactement (la casse ne
  compte pas).
- Les agents reçoivent les obstacles en cours dans la fiche du projet, comme données.

## Écarté pour l'instant

Pièces jointes, messages vocaux, relances par courriel, valeurs « supposé » et « déduit » :
à ajouter si le pilote les demande.
