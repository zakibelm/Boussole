# ADR 0014 : Gantt, coûts et rapport par projet

- **Statut :** proposé, à valider à la fusion par Zakaria Belmeddah
- **Date :** 2026-12-27

## Contexte

Le PMO veut voir, pour chaque projet, ce qui est fait, à faire, en cours et en attente, ce
qu'il coûte, son Gantt, et un rapport.

## Décision

1. **Quatre colonnes** : « En attente » s'ajoute au Kanban. Un obstacle dit chez qui ça bloque;
   « En attente » dit seulement que l'action ne peut pas avancer.
2. **Dates réelles** : commencer et terminer une action notent la date du jour. Le début et la
   fin prévue se saisissent sur la carte. Une action sans date est comptée à part, jamais
   placée au hasard dans le Gantt.
3. **Coûts** : lignes prévu et réel en dollars canadiens, réservées au PMO (`change_budget`).
4. **Rapport** : une page par projet, calculée à partir des données, à imprimer ou à garder en
   PDF. Aucun modèle n'est appelé.
5. **Graphiques en HTML et CSS**, sans bibliothèque; chaque valeur est aussi écrite en texte.

## Conséquences

- Deux colonnes facultatives dans `tasks` (migration 0007). En production (SQLite), elles sont
  ajoutées au démarrage : ajouts seulement, et arrêt si une colonne obligatoire manque.
- Le chargement par fichier complète les dates absentes et les coûts manquants, sans remplacer
  une donnée saisie.
- Un retour à une version antérieure à celle-ci ne sait pas lire une action « En attente » :
  remettre la sauvegarde faite avant le déploiement.
