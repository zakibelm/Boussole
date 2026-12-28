# ADR 0017 : la page Équipe et la connexion par compte

- **Statut :** proposé, à valider à la fusion par Zakaria Belmeddah
- **Date :** 2026-12-27
- **Modifie :** ADR 0009 (l'identité peut venir de l'application, plus seulement de nginx)

## Contexte

L'admin veut ajouter une personne, lui donner un mot de passe temporaire, et que la personne
remplisse elle-même sa fiche : nom, prénom, courriel, téléphone. Les comptes étaient dans un
fichier nginx, modifiable seulement sur le serveur.

## Décision

1. **Équipe** : une fiche par membre, avec ce qui lui est confié, fait et pas encore fait. Seul
   le PMO ajoute, corrige, ferme ou efface un compte (`manage_team`, `delete_data`). Chacun
   remplit sa propre fiche (`edit_own_profile`).
2. **Responsable** : une action peut être confiée à un membre. C'est facultatif.
3. **Mot de passe temporaire** : créé par le serveur, montré une seule fois à l'admin, valable
   7 jours. L'application n'envoie aucun courriel. À la première connexion, la personne choisit
   son mot de passe, puis remplit sa fiche; elle n'atteint aucune autre page avant.
4. **Connexion** : scrypt (bibliothèque standard) et sel par personne; jeton aléatoire dans un
   cookie HttpOnly, Secure, SameSite=Lax, dont seule l'empreinte est en base; 7 jours. Changer
   ou remplacer un mot de passe ferme toutes les connexions de la personne. Cinq essais par
   personne et par adresse en 15 minutes. Le refus est le même que le compte existe ou non.
5. **Éteinte par défaut** (`BOUSSOLE_ACCOUNTS=0`) : l'identité vient de nginx, comme avant.
   Allumée, `X-Remote-User` est ignoré et toute page exige une connexion.

## Vie privée (Loi 25)

- Quatre coordonnées, pour joindre la personne, rien d'autre. Un compte sans rôle ne les voit pas.
- Le journal garde un repère, jamais de coordonnées ni de mot de passe. L'identifiant de
  connexion y reste comme signature : il ne peut pas être un courriel.
- Retirer un membre efface sa fiche et ses connexions. Ses actions restent, sans responsable. Les
  sauvegardes gardent la fiche jusqu'à leur propre expiration.

## Conséquences

- Les essais de connexion sont comptés en mémoire : ils repartent à zéro au redémarrage, et
  l'application doit rester en un seul processus.
- Pas encore de deuxième facteur ni de « mot de passe oublié » : l'admin en redonne un temporaire.
- Passage en production : docs/runbooks/deploiement.md, « Comptes ».
