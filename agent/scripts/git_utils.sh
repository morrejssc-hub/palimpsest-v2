#!/usr/bin/env bash
# git_utils.sh — basic git operations for the agent to call via shell()
# This is a Gen 0 seed script. Agent can evolve or replace it in later generations.
set -euo pipefail

WORKSPACE="${1:-$(pwd)}"
cd "$WORKSPACE"

cmd="${2:-help}"

case "$cmd" in
  status)
    git status --short
    ;;
  diff)
    git diff && git diff --cached
    ;;
  log)
    n="${3:-10}"
    git --no-pager log -"$n" --oneline
    ;;
  branch)
    branch_name="${3:?branch name required}"
    git checkout -B "$branch_name"
    echo "OK: switched to branch $branch_name"
    ;;
  push)
    branch="${3:-$(git branch --show-current)}"
    git push origin "$branch" --force-with-lease
    echo "OK: pushed $branch"
    ;;
  *)
    echo "Usage: git_utils.sh <workspace> <status|diff|log|branch|push> [args...]"
    exit 1
    ;;
esac
