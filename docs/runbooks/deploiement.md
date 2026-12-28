# Déployer Boussole sur le VPS

Décisions : ADR 0009. Fichiers : `infra/deploy/`. Toutes les commandes en root sur le VPS,
dépôt cloné dans `/opt/boussole/src`.

## Déploiement courant

```bash
sudo /opt/boussole/src/infra/deploy/deploy.sh <étiquette-ou-commit>
```

Sauvegarde, construit `boussole:<commit>`, démarre, attend la sonde de santé. En cas
d'échec, revient tout seul à la version précédente. Version en service :
`cat /srv/boussole/current_tag`.

## Retour arrière

```bash
docker images boussole
sudo /opt/boussole/src/infra/deploy/rollback.sh <commit>
```

Le retour arrière ne touche pas aux données. Restaurer une sauvegarde (base abîmée par une
version) est une **décision humaine** : arrêter l'application, copier
`/var/backups/boussole/<date>/boussole.db` vers `/srv/boussole/data/boussole.db`, relancer,
puis `audit.cli verify --expect` avec la dernière ancre conservée hors du serveur.

## Nouvelle version d'un skill par défaut

Quand `config/agents.yaml` augmente le `skill_version` d'un agent (par exemple le
sélecteur, version 3 du 2026-11-02), le nouveau texte ne s'applique pas tout seul si
l'agent a déjà un historique en base. Après le déploiement, le PMO le verse à
l'historique (journalisé avant l'effet) :

```bash
docker exec boussole-prod-app-1 python -m boussole.platform.settings_store.cli adopt-default selector
```

La version précédente reste dans l'historique : retour arrière depuis la page Paramètres
(historique du skill, « Rétablir »), lui aussi journalisé. Sans effet si la dernière
version est déjà le défaut.

## Migration depuis le montage manuel (une seule fois)

Objectif : reprendre **les données et les clés actuelles**, sans perdre le journal signé.
L'ancien montage n'est jamais supprimé par cette procédure : il sert de retour arrière.

### État du serveur avant migration (vérifié le 2026-11-01)

| Élément | Ancien montage | Nouveau montage |
|---|---|---|
| Code | `/opt/boussole/src` (clone git) | idem, sur `phase-0/fondations` |
| Compose | `/opt/boussole/compose.yml`, projet `boussole`, conteneur `boussole` | `infra/deploy/compose.prod.yml`, projet `boussole-prod`, conteneur `boussole-prod-app-1` |
| Port | `127.0.0.1:8770` | `127.0.0.1:8000` |
| Base | volume `boussole_boussole-data` : `/data/boussole.db` | `/srv/boussole/data/boussole.db` |
| Coffre (clé OpenRouter, clé du journal) | volume : `/data/python_keyring/keyring_pass.cfg` | `/srv/boussole/secrets/python_keyring/keyring_pass.cfg` |
| Modèles d'embeddings | volume : `/data/fastembed/` | `/srv/boussole/data/models/` |
| Index RAG et PDF | `/opt/boussole/rag` (`rag_index.jsonl`, `pmbok8.pdf`) | `/srv/boussole/data/` |
| nginx | `/etc/nginx/sites-available/boussole.optigenius.pro`, proxy `127.0.0.1:8770` | même fichier, proxy `127.0.0.1:8000` |
| Comptes | `/etc/nginx/.htpasswd-boussole` : compte `zaki` | même fichier, conservé tel quel; `BOUSSOLE_ROLES=zaki=pmo` |
| Journal de référence | 62 entrées, embranchements documentés [32, 35] | 63 entrées après l'ancre de l'étape 1 |

Sauvegarde déjà faite : `/opt/boussole/backups/` (base et compose du 2026-11-01 20:04).

### Étapes (s'arrêter au premier écart)

1. Ancrer l'ancien journal et **conserver la ligne affichée hors du serveur** :
   ```bash
   docker exec boussole python -m boussole.platform.audit.cli anchor
   ```
2. Mettre le code à jour :
   ```bash
   cd /opt/boussole/src && git fetch && git checkout phase-0/fondations && git pull
   ```
3. Préparer l'hôte et la configuration :
   ```bash
   mkdir -p /srv/boussole/data/models /srv/boussole/secrets/python_keyring /var/log/boussole /var/backups/boussole
   cp /opt/boussole/src/infra/deploy/boussole.env.example /srv/boussole/boussole.env
   chmod 600 /srv/boussole/boussole.env
   ```
   Dans `boussole.env` : `BOUSSOLE_TRUST_PROXY_USER=1`, `BOUSSOLE_ROLES=zaki=pmo`,
   `BOUSSOLE_OPERATOR=zaki`, `BOUSSOLE_ALLOWED_ORIGINS=https://boussole.optigenius.pro`,
   `BOUSSOLE_ANCHOR_URL=<adresse HTTPS de réception des ancres, sans paramètre>` et
   `BOUSSOLE_ANCHOR_TOKEN=<jeton du script de réception>` (voir
   `docs/runbooks/journal-audit.md`). Ne **pas** définir
   `BOUSSOLE_DATABASE_URL` (la base est celle de `/srv/boussole/data`).
4. Arrêter l'ancien conteneur **sans le supprimer**, puis copier données et coffre :
   ```bash
   docker stop boussole
   docker run --rm -v boussole_boussole-data:/from:ro -v /srv/boussole:/to alpine sh -c '
     cp -p /from/boussole.db /to/data/ &&
     cp -p /from/python_keyring/keyring_pass.cfg /to/secrets/python_keyring/ &&
     cp -pR /from/fastembed/. /to/data/models/'
   cp -p /opt/boussole/rag/* /srv/boussole/data/
   chown -R 10001:10001 /srv/boussole/data /srv/boussole/secrets
   chmod 700 /srv/boussole/secrets /srv/boussole/secrets/python_keyring
   chmod 600 /srv/boussole/secrets/python_keyring/keyring_pass.cfg
   ```
5. Déployer (la table `llm_reservations` est créée au démarrage sous SQLite) :
   ```bash
   /opt/boussole/src/infra/deploy/deploy.sh <commit de phase-0/fondations>
   docker logs boussole-prod-app-1 2>&1 | tail -20
   ```
6. Vérifier le journal avec l'ancre de l'étape 1 : 63 entrées attendues, aucune erreur.
   ```bash
   docker exec boussole-prod-app-1 python -m boussole.platform.audit.cli verify --expect <ancre>
   ```
7. Basculer nginx sur le nouveau conteneur (un seul fichier pour ce `server_name`) :
   ```bash
   cp /etc/nginx/sites-available/boussole.optigenius.pro /etc/nginx/sites-available/boussole.optigenius.pro.bak
   cp /opt/boussole/src/infra/deploy/nginx/boussole.conf /etc/nginx/sites-available/boussole.optigenius.pro
   nginx -t && systemctl reload nginx
   ```
   Le `.bak` reste dans `sites-available`, jamais dans `sites-enabled`.
   Les comptes restent ceux de `/etc/nginx/.htpasswd-boussole` (fichier existant, ne pas le
   recréer). Ajouter un compte : `htpasswd -B /etc/nginx/.htpasswd-boussole <compte>` (sans
   `-c`, qui écraserait le fichier), puis l'ajouter à `BOUSSOLE_ROLES`.
8. Contrôles (doivent tous réussir) :
   ```bash
   curl -s -o /dev/null -w "%{http_code}
" https://boussole.optigenius.pro/settings                         # 401
   curl -s -o /dev/null -w "%{http_code}
" -H "X-Remote-User: zaki" https://boussole.optigenius.pro/settings # 401
   ss -tlnp | grep 8000                                                                                       # 127.0.0.1 seulement
   curl -s -o /dev/null -w "%{http_code}
" -X POST -H "Origin: https://evil.example" http://127.0.0.1:8000/settings/api-key/test            # 421
   curl -s -o /dev/null -w "%{http_code}
" -H "X-Remote-User: zaki" http://127.0.0.1:8000/projects                                    # 421 : adresse non déclarée
   ```
   Puis, avec le compte `zaki` : la page `/projects` s'affiche, et la page Paramètres
   montre la clé OpenRouter comme enregistrée (le coffre a été repris).
9. Installer les tâches quotidiennes : `cp /opt/boussole/src/infra/deploy/boussole.cron /etc/cron.d/boussole`.

### Si une étape échoue après l'étape 4 : retour exact à l'état d'avant

```bash
cd /opt/boussole/src && docker compose -p boussole-prod -f infra/deploy/compose.prod.yml down
cp /etc/nginx/sites-available/boussole.optigenius.pro.bak /etc/nginx/sites-available/boussole.optigenius.pro
nginx -t && systemctl reload nginx
docker start boussole
```

Ne jamais supprimer l'ancien conteneur `boussole` ni le volume `boussole_boussole-data` :
ce sera fait à la main après une semaine sans incident.

## Comptes : passer du mot de passe nginx à la connexion par compte

Décision : ADR 0017. Rien ne change tant que `BOUSSOLE_ACCOUNTS` vaut 0. L'ordre compte : à
aucun moment le site ne doit rester sans connexion.

1. Déployer la version qui connaît les comptes, réglage à 0. Noter son commit.
2. Créer le premier admin, au clavier, avec le **même identifiant que le compte nginx**
   (`zaki`), pour garder la même signature dans le journal :
   ```bash
   docker exec -it boussole-prod-app-1 python -m boussole.team.cli create-admin
   ```
3. Mettre `BOUSSOLE_ACCOUNTS=1` dans `/srv/boussole/boussole.env`, puis relancer avec
   `infra/deploy/rollback.sh <commit en service>`. Les deux mots de passe sont alors demandés :
   nginx, puis Z12 PM. Se connecter, remplir sa fiche, ouvrir Projets et Équipe.
4. Seulement si l'étape 3 réussit : dans **les deux** fichiers nginx (`pm.z12.agency` et
   `boussole.optigenius.pro`), copie de sauvegarde, puis
   - retirer `auth_basic` et `auth_basic_user_file`;
   - remplacer `proxy_set_header X-Remote-User $remote_user;` par
     `proxy_set_header X-Remote-User "sans-connexion";`. Avec cette valeur, l'application se
     ferme (503) si les comptes sont éteints par erreur.
   ```bash
   nginx -t && systemctl reload nginx
   ```
5. Contrôles, sans être connecté :
   ```bash
   curl -s -o /dev/null -w "%{http_code} %{redirect_url}\n" https://pm.z12.agency/projects                         # 303 /connexion
   curl -s -o /dev/null -w "%{http_code} %{redirect_url}\n" -H "X-Remote-User: zaki" https://pm.z12.agency/projects # 303 /connexion
   ```

**Revenir en arrière, dans cet ordre** : remettre les fichiers nginx sauvegardés et recharger
nginx; puis `BOUSSOLE_ACCOUNTS=0` et relancer. `deploy.sh` et `rollback.sh` refusent de démarrer
une version sans comptes tant que le réglage vaut 1.

Admin bloqué : relancer `create-admin` avec un autre identifiant, puis lui redonner un mot de
passe temporaire dans la page Équipe.

## Adresses publiques

Deux adresses, deux fichiers nginx versionnés : `infra/deploy/nginx/boussole.conf` et
`infra/deploy/nginx/pm.conf`. Toute adresse doit aussi figurer dans
`BOUSSOLE_ALLOWED_ORIGINS` : l'application refuse les autres (421), pour qu'un autre site du
serveur relié par erreur au port 8000 ne puisse pas choisir l'identité du visiteur.

## Sauvegardes

`infra/deploy/backup.sh` (avant chaque déploiement et chaque nuit) : base SQLite cohérente,
coffre, index RAG; 14 jours dans `/var/backups/boussole`.

`infra/deploy/offsite.sh` (chaque nuit à 2 h 30 UTC) envoie la dernière sauvegarde vers
Google Drive, **chiffrée avant l'envoi**, la retélécharge pour la comparer, puis garde 30
jours. Suivi : `tail /var/log/boussole/offsite.log`. Hostinger garde en plus une image
hebdomadaire du VPS entier.

**Sans les deux mots de passe de chiffrement, ces copies sont illisibles.** Ils sont dans
`/root/.config/rclone/rclone.conf`, donc perdus avec le serveur : en garder une copie dans
un gestionnaire de mots de passe (lignes `password` et `password2` de
`rclone config show offsite-crypt`).

### Essai de restauration (à refaire chaque trimestre)

```bash
R="$(sed -n 's/^BOUSSOLE_OFFSITE_REMOTE=//p' /srv/boussole/boussole.env)"
S="$(rclone lsf "$R" --dirs-only | sort | tail -n 1)"
T="$(mktemp -d /root/essai-restauration.XXXX)" && mkdir "$T/data"
rclone copy "$R$S" "$T"
mv "$T/boussole.db" "$T/data/" && tar -C "$T" -xzf "$T/secrets.tgz" && tar -C "$T/data" -xzf "$T/index.tgz"
chown -R 10001:10001 "$T/data" "$T/secrets"
docker run --rm --network none -v "$T/data:/app/data/local" -v "$T/secrets:/app/secrets" \
  "boussole:$(cat /srv/boussole/current_tag)" python -m boussole.platform.audit.cli verify
rm -rf "$T"
```

Attendu : « Journal intègre ».

## Charger de vrais projets

Le fichier JSON contient des données réelles : il ne va jamais dans le dépôt. Faire une
sauvegarde avant d'écrire. Sans `--write`, la commande dit seulement ce qu'elle ajouterait.

```bash
docker cp projets.json CONTENEUR:/tmp/projets.json
docker exec CONTENEUR python -m boussole.projects.load /tmp/projets.json --by zaki
docker exec CONTENEUR python -m boussole.projects.load /tmp/projets.json --by zaki --write
```

La relancer est sans danger : elle n'ajoute que les titres absents.
