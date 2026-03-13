from __future__ import annotations

import argparse
import sys

from .config import load_config
from .git_ops import GitError, checkout_repo
from .launcher import launch


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Thin git-based launcher runtime for Palimpsest")
    parser.add_argument("run", nargs="?", default="run")
    parser.add_argument("--repo-url", default="")
    parser.add_argument("--source-ref", default="")
    parser.add_argument("--target-ref", default="")
    parser.add_argument("--job-id", default="")
    # legacy flags kept for compatibility
    parser.add_argument("--repo-ref", default="")
    parser.add_argument("--repo-sha", default="")
    parser.add_argument("--workspace-dir", default="")
    parser.add_argument("--entry-command", default="")
    return parser


def main() -> None:
    parser = build_parser()
    args = parser.parse_args()

    try:
        config = load_config(
            repo_url=args.repo_url,
            source_ref=args.source_ref,
            target_ref=args.target_ref,
            job_id=args.job_id,
            repo_ref=args.repo_ref,
            repo_sha=args.repo_sha,
            workspace_dir=args.workspace_dir,
            entry_command=args.entry_command,
        )
        workspace = checkout_repo(
            repo_url=config.coordinates.repo_url,
            workspace_dir=config.workspace_dir,
            source_ref=config.coordinates.source_ref,
            preserve_workspace=config.preserve_workspace,
        )
        code = launch(config.entry_command, workspace, coordinates=config.coordinates)
        raise SystemExit(code)
    except (ValueError, GitError) as exc:
        print(f"[palimpsest-runtime] {exc}", file=sys.stderr)
        raise SystemExit(1)


if __name__ == "__main__":
    main()
