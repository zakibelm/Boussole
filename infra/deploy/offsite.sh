#!/usr/bin/env bash
# Copie la dernière sauvegarde HORS du serveur, chiffrée avant l'envoi (docs/runbooks/deploiement.md).
#   sudo infra/deploy/offsite.sh          (lancé chaque nuit par /etc/cron.d/boussole)
#
# 1. Refuse une sauvegarde de plus de 26 heures : backup.sh a échoué, il faut le voir.
# 2. Envoie avec rclone vers BOUSSOLE_OFFSITE_REMOTE, une destination de type « crypt ».
# 3. Retélécharge et compare octet par octet.
# 4. Ensuite seulement, efface les copies distantes de plus de 30 jours.
# Sort en erreur (code ≠ 0) au premier échec : rien n'est effacé.
set -euo pipefail

BACKUPS="${BOUSSOLE_BACKUPS:-/var/backups/boussole}"
ENV_FILE="${BOUSSOLE_HOME:-/srv/boussole}/boussole.env"
KEEP_DAYS="${BOUSSOLE_OFFSITE_DAYS:-30}"
MAX_AGE_MIN=$((26 * 60))

remote="${BOUSSOLE_OFFSITE_REMOTE:-$(sed -n 's/^BOUSSOLE_OFFSITE_REMOTE=//p' "$ENV_FILE" 2>/dev/null | tail -n 1)}"
if [ -z "$remote" ]; then
    echo "ERREUR : BOUSSOLE_OFFSITE_REMOTE vide, aucune copie hors du serveur." >&2
    exit 2
fi
# Le coffre des clés est dans la sauvegarde : jamais vers une destination en clair.
name="${remote%%[,:]*}"
settings="$(rclone config show "$name" 2>/dev/null || true)"
if ! grep -qx 'type = crypt' <<< "$settings"; then
    echo "ERREUR : la destination « $name » n'est pas chiffrée (type crypt exigé)." >&2
    exit 3
fi

latest="$(find "$BACKUPS" -mindepth 1 -maxdepth 1 -type d -name '20*Z' -mmin "-$MAX_AGE_MIN" | sort | tail -n 1)"
if [ -z "$latest" ] || [ ! -s "$latest/boussole.db" ]; then
    echo "ERREUR : aucune sauvegarde de moins de 26 heures dans $BACKUPS." >&2
    exit 4
fi

stamp="$(basename "$latest")"
rclone copy "$latest" "$remote$stamp" --retries 5
rclone check "$latest" "$remote$stamp" --download --retries 3
rclone delete "$remote" --min-age "${KEEP_DAYS}d" --retries 3
rclone rmdirs "$remote" --leave-root --retries 3
echo "Copie chiffrée vérifiée hors du serveur : $stamp"
