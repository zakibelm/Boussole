# ADR 0013 : corriger et supprimer un projet

- **Statut :** proposé, à valider à la fusion par Zakaria Belmeddah
- **Date :** 2026-12-27

## Contexte

Un projet de démonstration ou créé en double fausse les chiffres, et rien ne permettait de le
retirer. Le journal d'audit, en ajout seul, fait référence à chaque projet : effacer la ligne
du projet casserait cette preuve (contrainte `RESTRICT`).

## Décision

1. **Supprimer efface tout le contenu** (actions, obstacles et leur histoire, risques, budget,
   livrables, décisions, documents, nom et description). Il reste un identifiant vide et une
   ligne dans `removed_projects` : qui, quand.
2. **Réservé au PMO**, par l'action irréversible `delete_data`, en retapant le nom exact.
3. **Corriger le nom ou la description** passe par `edit_project` (chef de projet ou PMO).
4. Aucune corbeille : le retour se fait par la sauvegarde quotidienne.

## Conséquences

- Une table neuve, migration 0006; en production (SQLite), créée au démarrage.
- Les sauvegardes gardent le contenu supprimé jusqu'à leur expiration.
