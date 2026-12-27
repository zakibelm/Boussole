# ADR 0015 : une carte par projet, et la page du projet est son rapport

- **Statut :** proposé, à valider à la fusion par Zakaria Belmeddah
- **Date :** 2026-12-27
- **Modifie :** ADR 0012 et 0014 (Kanban de toutes les actions, page de rapport séparée)

## Contexte

Le Kanban général mélangeait les actions de tous les projets, avec des boutons différents
selon la colonne. Le PMO ne savait pas de quelle action il s'agissait. Il veut voir ses
projets, cliquer sur l'un d'eux, et trouver son avancement, ce qui est fait et ce qui reste.

## Décision

1. **Le Kanban général montre des projets**, sans bouton : toute la carte ouvre le projet.
2. **La colonne d'un projet est déduite de ses actions** : terminé si tout est fait, en
   attente si un obstacle arrête le travail ou si tout ce qui reste attend, à faire si rien
   n'est commencé, sinon en cours.
3. **La page du projet est le rapport complet** : avancement, actions faites et restantes,
   dépenses, heures, durée, puis les actions, ce qui bloque et le Gantt. Elle s'imprime. La
   page de rapport séparée disparaît.
4. **Un seul geste pour déplacer une action** : « Modifier », puis « Déplacer vers » et les
   mêmes colonnes partout.
5. **Temps investi** : des heures datées, avec ce à quoi elles ont servi (`log_time`). Une
   estimation se dit dans la note; l'application n'en calcule aucune.

## Conséquences

- Une table neuve, `time_entries` (migration 0008), créée au démarrage en production.
