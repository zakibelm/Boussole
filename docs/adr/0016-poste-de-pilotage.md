# ADR 0016 : un poste de pilotage, clair ou sombre, en trois langues

- **Statut :** proposé, à valider à la fusion par Zakaria Belmeddah
- **Date :** 2026-12-27
- **Modifie :** ADR 0014 et 0015 (présentation seulement : ni les données ni les règles)

## Contexte

L'ancienne présentation montrait tout sur une longue page. Deux maquettes ont été essayées à
l'écran, puis combinées : la structure de la première, le dégradé et les anneaux de la seconde.

## Décision

1. **Projets** : la liste à gauche, le projet choisi à droite, sur un seul écran d'ordinateur.
2. **La page d'un projet a des sections** (rapport, actions, ce qui bloque, dépenses, temps,
   Gantt, modifier). Chaque section a son adresse. À l'impression, toutes sortent.
3. **Une action se glisse d'une colonne à l'autre.** Le geste envoie le même formulaire que
   « Modifier », puis « Déplacer » : mêmes droits, même journal d'audit.
4. **Clair ou sombre** : le réglage de l'appareil, ou le bouton du menu.
5. **Français, anglais, arabe (de droite à gauche)** : les pages restent écrites en français,
   `langues.js` traduit l'interface dans le navigateur. Ce que les gens écrivent porte
   `translate="no"` et reste dans sa langue. Une phrase absente du dictionnaire reste en français.
6. **Aucune ressource externe** : polices (OFL) et GSAP 3.13 (licence standard, gratuite) sont
   servis par l'application.

## Conséquences

- Sans JavaScript, toutes les sections s'affichent et chaque formulaire marche.
- Le mode et la langue sont gardés dans le navigateur, pas dans le compte.
- Un nouveau texte d'interface s'ajoute aussi à `langues.js`.
- Les traductions arabes n'ont pas encore été relues par une personne.
- Aucune migration de la base.
