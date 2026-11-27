#!/usr/bin/env bash
set -euo pipefail

BASE_DIR="${GODMANAGER_BASE_DIR:-$HOME/godmanagerbot}"
APP_DIR="$BASE_DIR/app"
SECRETS_DIR="$BASE_DIR/secrets"
STATE_DIR="$BASE_DIR/state"
DEPLOYED_SHA_FILE="$STATE_DIR/deployed-sha"

mkdir -p "$STATE_DIR"
exec 9>"$STATE_DIR/deploy.lock"
flock -n 9 || exit 0

required_secrets=(
  deploy.env
  app.env
  botAccount.session
  monitorAccount.session
  monitor_chats.txt
  keywords.txt
)

for file in "${required_secrets[@]}"; do
  test -r "$SECRETS_DIR/$file"
done

if [[ ! -d "$APP_DIR/.git" ]]; then
  git clone https://github.com/Tigelt/GodManagerBot.git "$APP_DIR"
fi

git -C "$APP_DIR" fetch --quiet --prune origin main
target_sha="$(git -C "$APP_DIR" rev-parse origin/main)"
deployed_sha="$(cat "$DEPLOYED_SHA_FILE" 2>/dev/null || true)"

if [[ "$target_sha" == "$deployed_sha" ]]; then
  exit 0
fi

echo "Deploying GodManagerBot $target_sha"
git -C "$APP_DIR" checkout --detach --force "$target_sha"

docker compose \
  --file "$APP_DIR/docker-compose.yml" \
  --env-file "$SECRETS_DIR/deploy.env" \
  up -d --build --remove-orphans

sleep 10
running_count="$(
  docker compose \
    --file "$APP_DIR/docker-compose.yml" \
    --env-file "$SECRETS_DIR/deploy.env" \
    ps --status running --services | wc -l
)"

if [[ "$running_count" -ne 2 ]]; then
  docker compose \
    --file "$APP_DIR/docker-compose.yml" \
    --env-file "$SECRETS_DIR/deploy.env" \
    ps
  exit 1
fi

printf '%s\n' "$target_sha" > "$DEPLOYED_SHA_FILE"
docker image prune -f >/dev/null
echo "Deployed GodManagerBot $target_sha"

