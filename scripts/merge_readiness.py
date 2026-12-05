"""Read-only pre-merge check: current CI and unresolved review conversations."""

from __future__ import annotations

import argparse
import json
import re
import subprocess


def gh(*args: str) -> dict:
    return json.loads(subprocess.check_output(["gh", *args], text=True))


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("number", type=int)
    args = parser.parse_args()
    try:
        repo = gh("repo", "view", "--json", "name,owner")
        owner, name = repo["owner"]["login"], repo["name"]
        query = """query($owner:String!,$name:String!,$number:Int!) {
          repository(owner:$owner,name:$name) { pullRequest(number:$number) {
            headRefOid state isDraft mergeStateStatus
            reviewThreads(first:100) { nodes { isResolved }
              pageInfo { hasNextPage } }
          } }
        }"""
        result = gh(
            "api", "graphql", "-f", f"query={query}", "-f", f"owner={owner}",
            "-f", f"name={name}", "-F", f"number={args.number}",
        )
        pr = result["data"]["repository"]["pullRequest"]
        if pr["state"] != "OPEN" or pr["isDraft"] or pr["mergeStateStatus"] != "CLEAN":
            raise ValueError("PR must be open, ready and CLEAN (including up-to-date checks).")
        threads = pr["reviewThreads"]
        if threads["pageInfo"]["hasNextPage"] or any(
            not thread["isResolved"] for thread in threads["nodes"]
        ):
            raise ValueError("Review conversations unresolved or too many to verify safely.")
        sha = pr["headRefOid"]
        if not re.fullmatch(r"[0-9a-f]{40}", sha):
            raise ValueError("Invalid head SHA.")
        checks = gh("api", f"repos/{owner}/{name}/commits/{sha}/check-runs?per_page=100")
        runs = checks["check_runs"]
        # Pull requests run the Linux matrix only; Windows runs on main after the merge (ci.yml).
        expected = {"Agentic gate", "Plan verification matrix"} | {
            f"{scope} (ubuntu-24.04)" for scope in ("core", "frontend", "rust")
        }
        if checks["total_count"] > len(runs) or not expected <= {r["name"] for r in runs}:
            raise ValueError("Missing checks or incomplete check pagination.")
        if any(r["status"] != "completed" or r["conclusion"] != "success" for r in runs):
            raise ValueError("All checks must finish successfully on the current head.")
        print(f"Ready: PR #{args.number}, head {sha}; review threads resolved.")
        print("Merge with --match-head-commit using this SHA; recheck if the PR changes.")
        return 0
    except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError) as exc:
        print(f"NOT READY: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
