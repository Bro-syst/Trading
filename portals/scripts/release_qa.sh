#!/usr/bin/env bash
set -euo pipefail

workspace_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
qa_tmp_parent="${TMPDIR:-/tmp}"
qa_tmp_dir="$(mktemp -d "${qa_tmp_parent%/}/otc-release-qa.XXXXXX")"
image_suffix="${PPID}-$$"
backend_image="otc-qa-backend:$image_suffix"
admin_image="otc-qa-admin:$image_suffix"
client_image="otc-qa-client:$image_suffix"

cleanup() {
  status=$?
  trap - EXIT INT TERM HUP
  docker image rm --force "$backend_image" "$admin_image" "$client_image" >/dev/null 2>&1 || true
  case "$qa_tmp_dir" in
    "${qa_tmp_parent%/}"/otc-release-qa.*)
      rm -rf -- "$qa_tmp_dir"
      ;;
    *)
      echo "Refusing to remove unexpected release-QA path." >&2
      status=1
      ;;
  esac
  exit "$status"
}
trap cleanup EXIT INT TERM HUP

for package_dir in admin-portal client-portal qa; do
  if [[ ! -d "$workspace_dir/$package_dir/node_modules" ]]; then
    echo "Missing dependencies in $package_dir; run npm ci there first." >&2
    exit 2
  fi
done

(
  cd "$workspace_dir/backend"
  COVERAGE_FILE="$qa_tmp_dir/backend.coverage" bash scripts/final_gate.sh
)

for package_dir in admin-portal client-portal qa; do
  npm --prefix "$workspace_dir/$package_dir" ci --ignore-scripts --dry-run --offline
  npm --prefix "$workspace_dir/$package_dir" ls --depth=0
done

npm --prefix "$workspace_dir/admin-portal" run lint
(
  cd "$workspace_dir/admin-portal"
  ./node_modules/.bin/vitest run --coverage \
    --coverage.reportsDirectory="$qa_tmp_dir/admin-coverage"
)
npm --prefix "$workspace_dir/client-portal" run lint
(
  cd "$workspace_dir/client-portal"
  ./node_modules/.bin/vitest run --coverage \
    --coverage.reportsDirectory="$qa_tmp_dir/client-coverage"
)

digest="0000000000000000000000000000000000000000000000000000000000000000"
OTC_BACKEND_IMAGE_REPOSITORY=registry.invalid/otc-backend \
OTC_BACKEND_IMAGE_SHA256="$digest" \
OTC_ADMIN_IMAGE_REPOSITORY=registry.invalid/otc-admin \
OTC_ADMIN_IMAGE_SHA256="$digest" \
OTC_CLIENT_IMAGE_REPOSITORY=registry.invalid/otc-client \
OTC_CLIENT_IMAGE_SHA256="$digest" \
OTC_ENV_FILE="$workspace_dir/deployment/production.env.example" \
docker compose --file "$workspace_dir/deployment/compose.production.yaml" config \
  >"$qa_tmp_dir/compose.rendered.yaml"

docker build --file "$workspace_dir/backend/Dockerfile" --tag "$backend_image" "$workspace_dir"
docker build --file "$workspace_dir/admin-portal/Dockerfile" --tag "$admin_image" "$workspace_dir"
docker build --file "$workspace_dir/client-portal/Dockerfile" --tag "$client_image" "$workspace_dir"

bash "$workspace_dir/qa/scripts/run_browser_acceptance.sh"
