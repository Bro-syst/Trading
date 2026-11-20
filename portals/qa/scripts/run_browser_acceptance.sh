#!/usr/bin/env bash
set -euo pipefail

workspace_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")/../.." && pwd)"
qa_tmp_parent="${TMPDIR:-/tmp}"
qa_tmp_dir="$(mktemp -d "${qa_tmp_parent%/}/otc-browser-qa.XXXXXX")"
admin_pid=""
client_pid=""

cleanup() {
  status=$?
  trap - EXIT INT TERM HUP
  for process_id in "$admin_pid" "$client_pid"; do
    if [[ -n "$process_id" ]] && kill -0 "$process_id" 2>/dev/null; then
      kill "$process_id" 2>/dev/null || true
      wait "$process_id" 2>/dev/null || true
    fi
  done
  case "$qa_tmp_dir" in
    "${qa_tmp_parent%/}"/otc-browser-qa.*)
      rm -rf -- "$qa_tmp_dir"
      ;;
    *)
      echo "Refusing to remove unexpected QA path." >&2
      status=1
      ;;
  esac
  exit "$status"
}
trap cleanup EXIT INT TERM HUP

for executable in \
  "$workspace_dir/admin-portal/node_modules/.bin/tsc" \
  "$workspace_dir/admin-portal/node_modules/.bin/vite" \
  "$workspace_dir/client-portal/node_modules/.bin/tsc" \
  "$workspace_dir/client-portal/node_modules/.bin/vite" \
  "$workspace_dir/qa/node_modules/.bin/playwright"; do
  if [[ ! -x "$executable" ]]; then
    echo "Missing QA dependency: $executable" >&2
    exit 2
  fi
done

(
  cd "$workspace_dir/admin-portal"
  ./node_modules/.bin/tsc --noEmit
  ./node_modules/.bin/vite build --outDir "$qa_tmp_dir/admin-dist" --emptyOutDir
)
(
  cd "$workspace_dir/client-portal"
  ./node_modules/.bin/tsc --noEmit
  ./node_modules/.bin/vite build --outDir "$qa_tmp_dir/client-dist" --emptyOutDir
)

(
  cd "$workspace_dir/admin-portal"
  exec ./node_modules/.bin/vite preview --host 127.0.0.1 --port 4173 --strictPort \
    --outDir "$qa_tmp_dir/admin-dist"
) >"$qa_tmp_dir/admin-preview.log" 2>&1 &
admin_pid=$!

(
  cd "$workspace_dir/client-portal"
  exec ./node_modules/.bin/vite preview --host 127.0.0.1 --port 4174 --strictPort \
    --outDir "$qa_tmp_dir/client-dist"
) >"$qa_tmp_dir/client-preview.log" 2>&1 &
client_pid=$!

wait_for_server() {
  url=$1
  process_id=$2
  log_file=$3
  for _attempt in $(seq 1 120); do
    if curl --fail --silent --show-error "$url" >/dev/null 2>&1; then
      return 0
    fi
    if ! kill -0 "$process_id" 2>/dev/null; then
      sed -n '1,160p' "$log_file" >&2
      return 1
    fi
    sleep 0.25
  done
  sed -n '1,160p' "$log_file" >&2
  return 1
}

wait_for_server "http://127.0.0.1:4173/login" "$admin_pid" "$qa_tmp_dir/admin-preview.log"
wait_for_server "http://127.0.0.1:4174/login" "$client_pid" "$qa_tmp_dir/client-preview.log"

export OTC_ADMIN_QA_ORIGIN=http://127.0.0.1:4173
export OTC_CLIENT_QA_ORIGIN=http://127.0.0.1:4174
export OTC_QA_OUTPUT_DIR="$qa_tmp_dir/playwright"
cd "$workspace_dir/qa"
./node_modules/.bin/tsc --noEmit
./node_modules/.bin/playwright test
