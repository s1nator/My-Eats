#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
folder=${FOLDER_ID:-b1goqb8n36rv7dbr9s1j}
version=${VERSION:-1.0.0}
tmp=$(mktemp -d)
trap 'rm -rf "$tmp"' EXIT
cloud() { yc "$@" --folder-id "$folder" --format json; }
field() { python3 -c 'import json,sys; print(json.load(sys.stdin)[sys.argv[1]])' "$1"; }
lookup() { cloud "$1" "$2" get --name "$3" | field "${4:-id}"; }
ensure() {
  local group=$1 resource=$2 name=$3 found
  shift 3
  found=$(cloud "$group" "$resource" list | python3 -c '
import json,sys
print(next((r["id"] for r in json.load(sys.stdin) or [] if r["name"]==sys.argv[1]), ""))' "$name")
  if [[ -z "$found" ]]; then
    cloud "$group" "$resource" create --name "$name" "$@" | field id
  else
    echo "$found"
  fi
}
bind() {
  cloud "$1" "$2" add-access-binding "$3" --role "$4" --service-account-id "$5" >/dev/null
}
bootstrap() {
  local runtime gateway db name
  runtime=$(ensure iam service-account eats-runtime)
  gateway=$(ensure iam service-account eats-router)
  db=$(ensure ydb database eats-db --serverless --location ru-central1 \
    --sls-enable-throttling-rcu --sls-throttling-rcu 50 --sls-provisioned-rcu 0 --sls-storage-size 1GB)
  bind ydb database "$db" ydb.editor "$runtime"
  for name in eats-a eats-b eats-web eats-schema; do
    ensure serverless function "$name" >/dev/null
    if [[ $name != eats-schema ]]; then
      bind serverless function "$name" functions.functionInvoker "$gateway"
    fi
  done
}
package_api() {
  mkdir -p "$tmp/api"
  cp api/index.py api/requirements.txt "$tmp/api/"
  python3 build.py "$tmp/api" api
  runtime=$(lookup iam service-account eats-runtime)
  endpoint=$(lookup ydb database eats-db ydb_full_endpoint)
}
publish() {
  local name=$1 source=$2 entry=$3 memory=$4
  shift 4
  echo "Publishing $name" >&2
  cloud serverless function version create --function-name "$name" --runtime python312 \
    --entrypoint "index.$entry" --memory "$memory" --execution-timeout 20s \
    --source-path "$source" "$@" >/dev/null
}
limit() {
  local name
  for name in eats-a eats-b eats-web eats-schema; do
    cloud serverless function set-scaling-policy "$name" --tag '$latest' \
      --zone-instances-limit 2 --zone-requests-limit 4 >/dev/null
  done
}
schema() {
  package_api
  publish eats-schema "$tmp/api" schema 256MB --service-account-id "$runtime" \
    --environment "YDB_URL=$endpoint"
  yc serverless function invoke eats-schema --folder-id "$folder" --data '{}' | grep schema-ready
}
functions() {
  local replica
  package_api
  for replica in a b; do
    publish "eats-$replica" "$tmp/api" handler 256MB --service-account-id "$runtime" \
      --environment "YDB_URL=$endpoint,VERSION=v$version-$replica"
  done
}
build_web() {
  mkdir -p "$tmp/web"
  if [[ -n ${PREBUILT:-} ]]; then
    cp "$PREBUILT/index.html" "$tmp/web/"
    return
  fi
  (cd ../frontend
   if [[ ! -x node_modules/.bin/vite ]]; then npm ci; fi
   VITE_SERVERLESS=true VITE_VERSION="$version" VITE_API_BASE_URL='' npm run build)
  python3 build.py "$tmp/web" web
}
web() {
  build_web
  cp web/index.py "$tmp/web/"
  publish eats-web "$tmp/web" handler 128MB
}
route() {
  local mode=$1 action=$2 web_id a b gateway
  web_id=$(lookup serverless "$mode" eats-web)
  a=$(lookup serverless function eats-a)
  b=$(lookup serverless function eats-b)
  gateway=$(lookup iam service-account eats-router)
  python3 gateway.py "$gateway" "$mode" "$web_id" "$a" > "$tmp/spec.json"
  cloud serverless api-gateway "$action" eats-gateway --spec "$tmp/spec.json" \
    --variables "backend=$a" --canary-weight 50 --canary-variables "backend=$b" >/dev/null
  echo "https://$(lookup serverless api-gateway eats-gateway domain)"
}
image() {
  : "${IMAGE:?Set IMAGE to cr.yandex/REGISTRY_ID/eats-web:TAG}"
  build_web
  cp Dockerfile "$tmp/web/"
  docker buildx build --platform linux/amd64 --provenance=false --push -t "$IMAGE" "$tmp/web"
}
container() {
  : "${IMAGE:?Set IMAGE to a pushed cr.yandex image listening on port 8080}"
  : "${REGISTRY_ID:?Set REGISTRY_ID}"
  local id puller
  id=$(ensure serverless container eats-web)
  puller=$(ensure iam service-account eats-puller)
  bind container registry "${REGISTRY_ID:?Set REGISTRY_ID}" container-registry.images.puller "$puller"
  bind serverless container "$id" serverless-containers.containerInvoker "$(lookup iam service-account eats-router)"
  cloud serverless container revision deploy --container-id "$id" --image "$IMAGE" \
    --service-account-id "$puller" --memory 128MB --cores 1 --concurrency 4 \
    --zone-instances-limit 2 >/dev/null
  route container update
}
case "${1:-all}" in
  all)
    bootstrap
    schema
    functions
    web
    limit
    if lookup serverless api-gateway eats-gateway >/dev/null 2>&1; then
      route function update
    else
      route function create
    fi ;;
  review)
    grant() {
      cloud "$1" "$2" add-access-binding "$3" --role "$4" --user-yandex-login digisturm >/dev/null
    }
    grant resource-manager folder "$folder" resource-manager.auditor
    grant ydb database eats-db ydb.viewer
    grant serverless api-gateway eats-gateway api-gateway.viewer
    for name in eats-a eats-b eats-web eats-schema; do
      grant serverless function "$name" functions.editor
    done
    grant iam service-account eats-runtime iam.serviceAccounts.user
    echo "Access bindings added for digisturm@yandex.ru" ;;
  functions|web|schema|image|container) "$1" ;;
  use-web) route function update ;;
  *) echo "all | functions | web | schema | image | container | use-web | review" >&2; exit 2 ;;
esac
