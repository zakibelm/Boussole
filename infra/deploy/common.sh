#!/usr/bin/env bash
# Fonctions partagées par deploy.sh et rollback.sh.
#
# Projet compose « boussole-prod », distinct de l'ancien montage manuel (projet
# « boussole », conteneur « boussole ») : aucune commande d'ici ne le touche. Pas de
# --remove-orphans pour la même raison.

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
export BOUSSOLE_HOME="${BOUSSOLE_HOME:-/srv/boussole}"
PROJECT="boussole-prod"
CONTAINER="${PROJECT}-app-1"

compose() {
    docker compose -f "$ROOT/infra/deploy/compose.prod.yml" -p "$PROJECT" "$@"
}

# Démarre l'image boussole:<étiquette> et attend que la sonde de santé réponde.
start_tag() {
    local tag="$1"
    if grep -qs '^BOUSSOLE_ACCOUNTS=1' "$BOUSSOLE_HOME/boussole.env" && ! knows_accounts "$tag"; then
        echo "Refusé : $tag ne connaît pas la connexion par compte, le site serait ouvert à tous." >&2
        echo "D'abord remettre le mot de passe nginx (docs/runbooks/deploiement.md, « Comptes »)." >&2
        return 1
    fi
    BOUSSOLE_IMAGE_TAG="$tag" compose up -d
    wait_healthy
}

# Une version d'avant l'ADR 0017 ignore BOUSSOLE_ACCOUNTS et se fie à nginx.
knows_accounts() {
    docker run --rm --entrypoint python "boussole:$1" -c "import boussole.team.accounts" 2>/dev/null
}

wait_healthy() {
    local status=""
    for _ in $(seq 1 30); do
        status="$(docker inspect --format '{{.State.Health.Status}}' "$CONTAINER" 2>/dev/null || true)"
        if [ "$status" = "healthy" ]; then
            return 0
        fi
        sleep 3
    done
    echo "Sonde de santé : ${status:-aucune réponse} après 90 s" >&2
    return 1
}
