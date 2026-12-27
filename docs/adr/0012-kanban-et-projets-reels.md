# ADR 0012 : Kanban, vrais projets, et la théorie hors des écrans

- **Statut :** proposé, à valider à la fusion par Zakaria Belmeddah
- **Date :** 2026-12-27
- **Modifie :** ADR 0003 (création d'un projet) et ADR 0011 (données manquantes, urgent)

## Contexte

Le PMO veut suivre ses vrais projets : où ils en sont et ce qu'il reste à faire. L'écran lui
demandait plutôt de choisir une approche (prédictive, adaptative, hybride) et citait le
PMBOK. Sa décision du 27 décembre 2026 : du pratique, aucune théorie à l'écran.

## Décision

1. **Un Kanban par projet et un pour tous les projets** : À faire, En cours, Terminé. Ce qui
   bloque reste un obstacle (ADR 0011), pas une quatrième colonne.
2. **L'avancement est la part des actions terminées**, sans les actions retirées, arrondie
   vers le bas.
3. **Chaque écriture est signée par une personne** (`edit_task`, niveau assistance) et
   journalisée sans le texte saisi. Si la carte a bougé entre-temps, la personne est avertie.
4. **Créer un projet n'appelle plus de modèle** : c'est immédiat et gratuit.
5. **L'approche et les questions au PMO quittent les écrans.** Leurs adresses et leurs
   garde-fous restent en place et testés; les supprimer serait une décision à part.
6. **Un projet sans problème est « en cours », puis « terminé »** quand toutes ses actions le
   sont. « Va bien » disait plus que ce que les données prouvent.
7. **« Données manquantes » veut dire : aucune action saisie.** Un budget ou un livrable
   absent ne change plus l'état du projet.
8. **Chargement par fichier** (`boussole.projects.load`) : essai par défaut, n'ajoute que ce
   qui manque, ne modifie jamais une donnée saisie. Le fichier reste hors du dépôt public.

## Conséquences

- Aucun changement de schéma : la table `tasks` existait déjà.
- Les anciennes propositions d'approche en attente ne figurent plus dans « Urgent ».
- L'état chargé est une photo à une date : il ne suit pas GitHub tout seul.
