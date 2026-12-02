#!/usr/bin/env bash
# Update the backend on the server from GitHub main, but only when that commit's CI passed.
# Run by autodeploy.timer every 5 minutes (see README.md, "Automatic updates"); by hand: ./autodeploy.sh [--dry-run | --check]
# (--check only runs the health check). The backend's port is not published on the host (only Caddy reaches it), so every
# check and backup goes through "docker compose exec".
#
# Pull-based on purpose: the server asks GitHub, so no SSH port has to be open to GitHub and no key is stored on GitHub.
# Steps: lock -> fetch -> stop if nothing new / local changes / not a fast-forward / commit failed before -> wait until the
# required CI checks passed -> back up PostgreSQL and MongoDB -> fast-forward -> build -> restart -> check health and models
# -> on failure roll back to the previous commit and remember the failed one, so it is not tried again.
# The whole script is inside main(): bash reads it completely before running, so a "git pull" that changes this file is safe.
set -euo pipefail

main() {
  local repo="${AUTODEPLOY_REPO:-$HOME/annotation-tool}"
  local branch="main"
  local gh_repo="Astha222/Language-Annotation-Tool-with-NER-and-ML-Translation"
  local required="backend (3.11)|backend (3.12)|frontend"          # job names in .github/workflows/ci.yml
  local compose_dir="$repo/deploy/oracle"
  local backups="${AUTODEPLOY_BACKUPS:-$HOME/backups}"
  local keep_backups=20
  local state="$HOME/.annotation-autodeploy-failed"                  # the last commit that failed its check
  local logfile="$HOME/autodeploy.log"
  local dry_run=0
  [ "${1:-}" = "--dry-run" ] && dry_run=1

  log() { printf '%s %s\n' "$(date -u +%Y-%m-%dT%H:%M:%SZ)" "$*" | tee -a "$logfile"; }

  if [ "${1:-}" = "--check" ]; then
    healthy
    return
  fi

  exec 9>/tmp/annotation-autodeploy.lock
  flock -n 9 || { log "another update is running; skipped"; return 0; }

  cd "$repo"
  git fetch -q origin "$branch"
  local current target
  current="$(git rev-parse HEAD)"
  target="$(git rev-parse "origin/$branch")"
  if [ "$current" = "$target" ] && [ "$dry_run" = 0 ]; then
    return 0                                                           # nothing new: stay quiet
  fi
  if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
    log "STOP: tracked files were changed on the server; not updating (git status shows them)"
    return 1
  fi
  if ! git merge-base --is-ancestor "$current" "$target"; then
    log "STOP: origin/$branch ${target:0:7} is not ahead of ${current:0:7}; not updating"
    return 1
  fi
  if [ -f "$state" ] && [ "$(cat "$state")" = "$target" ]; then
    return 0                                                           # this commit failed its check before: wait for a newer one
  fi

  # CI of the target commit (public repository: no token needed; one call per new commit)
  local verdict
  verdict="$(curl -fsS -H 'Accept: application/vnd.github+json' \
      "https://api.github.com/repos/$gh_repo/commits/$target/check-runs?per_page=100" | REQUIRED="$required" python3 -c '
import json, os, sys
runs = {r["name"]: r for r in json.load(sys.stdin).get("check_runs", [])}
states = []
for name in os.environ["REQUIRED"].split("|"):
    r = runs.get(name)
    states.append("missing" if r is None else r["conclusion"] or r["status"])
print("passed" if all(s == "success" for s in states) else
      "failed" if any(s in ("failure", "cancelled", "timed_out", "action_required") for s in states) else "waiting")
')" || { log "could not read the CI result of ${target:0:7}; will try again"; return 0; }

  if [ "$dry_run" = 1 ]; then
    log "dry run: HEAD ${current:0:7}, origin/$branch ${target:0:7}, CI of the target: $verdict; nothing changed"
    return 0
  fi
  case "$verdict" in
    waiting) return 0 ;;                                               # CI still running: next run will see it
    failed)  log "CI failed for ${target:0:7}; not deploying it"; echo "$target" > "$state"; return 0 ;;
  esac

  log "updating ${current:0:7} -> ${target:0:7} (CI passed)"
  local ts
  ts="$(date -u +%Y%m%d-%H%M%S)"
  mkdir -p "$backups"
  (cd "$compose_dir" && docker compose exec -T postgres pg_dump -U annotation -d annotationtool) | gzip > "$backups/postgres-$ts.sql.gz"
  (cd "$compose_dir" && docker compose exec -T mongo mongodump --quiet --archive --gzip) > "$backups/mongo-$ts.archive.gz"
  ls -1t "$backups"/postgres-*.sql.gz | tail -n +$((keep_backups + 1)) | xargs -r rm --
  ls -1t "$backups"/mongo-*.archive.gz | tail -n +$((keep_backups + 1)) | xargs -r rm --
  log "backups: $backups/*-$ts.*"

  if deploy "$target" && healthy; then
    log "OK: now on ${target:0:7}"
    rm -f "$state"
    return 0
  fi
  log "FAILED on ${target:0:7}: rolling back to ${current:0:7}"
  echo "$target" > "$state"
  if deploy "$current" && healthy; then
    log "rolled back: running ${current:0:7} again (database changes made by the new version stay; backups: *-$ts.*)"
  else
    log "ROLLBACK ALSO FAILED: check by hand (docker compose logs backend); backups: *-$ts.*"
  fi
  return 1
}

deploy() {                     # $1 = commit; the working tree has no local changes (checked above). Called inside "if", where set -e is off
  git -C "$repo" reset -q --hard "$1" || return 1
  (cd "$compose_dir" && docker compose build -q backend && docker compose up -d) >>"$logfile" 2>&1 || return 1
}

healthy() {                    # the API answers and no model failed to load (waits up to 10 minutes for slow first loads)
  local i status
  for i in $(seq 1 120); do
    # asked inside the backend container: its port is not published on the host
    status="$(cd "$compose_dir" && docker compose exec -T backend python -c '
import json, urllib.request
try:
    pre = json.load(urllib.request.urlopen("http://127.0.0.1:8000/health/models", timeout=5)).get("preload", {})
except Exception:
    print("down")
    raise SystemExit(0)
s = [v.get("status") for v in pre.values()]
print("failed" if "failed" in s else "loading" if any(x != "ready" for x in s) else "ready")
' 2>/dev/null || echo "down")"
    case "$status" in
      ready)  log "check: health/models ready"; return 0 ;;
      failed) log "check: a model failed to load"; return 1 ;;
    esac
    sleep 5
  done
  log "check: not ready after 10 minutes (last state: $status)"
  return 1
}

main "$@"
