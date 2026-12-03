#!/usr/bin/env python3
"""Create or update the project's labels, milestones and issues from backlog.json.

Idempotent: an issue is identified by its "[ID]" title prefix and is never
duplicated. Existing issues get their labels/milestone/body refreshed only with
--update. Uses the GitHub CLI (gh), which must be authenticated.

Usage:
  python scripts/project/bootstrap_issues.py --repo OWNER/NAME --dry-run
  python scripts/project/bootstrap_issues.py --repo OWNER/NAME
  python scripts/project/bootstrap_issues.py --render-md docs/process/BACKLOG.md
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
EXEC_LABEL = {"L": "exec:laptop", "C": "exec:cloud", "O": "exec:owner"}


def load_backlog(path: Path) -> dict:
    data = json.loads(path.read_text(encoding="utf-8"))
    validate(data)
    return data


def validate(data: dict) -> None:
    """Fail closed on any inconsistency before touching GitHub."""
    ms_keys = {m["key"] for m in data["milestones"]}
    label_names = {lab["name"] for lab in data["labels"]}
    ids = [i["id"] for i in data["issues"]]
    errors = []
    if len(ids) != len(set(ids)):
        errors.append("duplicate issue ids")
    for issue in data["issues"]:
        iid = issue["id"]
        if issue["ms"] not in ms_keys:
            errors.append(f"{iid}: unknown milestone {issue['ms']}")
        if not iid.startswith(issue["ms"] + "-"):
            errors.append(f"{iid}: id prefix does not match milestone {issue['ms']}")
        for lab in issue["labels"]:
            if lab not in label_names:
                errors.append(f"{iid}: unknown label {lab}")
        if issue["ms"] == "C" and {"board", "vivado"} & set(issue["labels"]):
            errors.append(f"{iid}: board/vivado work cannot be in the cloud sprint")
        for dep in issue.get("depends", []):
            if dep not in ids:
                errors.append(f"{iid}: unknown dependency {dep}")
        if not issue.get("done_when"):
            errors.append(f"{iid}: no done_when criteria")
    if not errors:
        try:
            waves(data)
        except ValueError as exc:
            errors.append(str(exc))
    if errors:
        raise SystemExit("backlog.json invalid:\n  " + "\n  ".join(errors))


def waves(data: dict) -> dict[str, int]:
    """Wave = length of the longest dependency chain before an issue (0 = no deps).
    Issues in the same wave never depend on each other, so they can run in parallel
    (except that board issues share one board and run one at a time)."""
    deps = {i["id"]: i.get("depends", []) for i in data["issues"]}
    level: dict[str, int] = {}
    visiting: set[str] = set()

    def visit(n: str) -> int:
        if n in level:
            return level[n]
        if n in visiting:
            raise ValueError(f"dependency cycle through {n}")
        visiting.add(n)
        level[n] = 1 + max((visit(m) for m in deps[n]), default=-1)
        visiting.discard(n)
        return level[n]

    for n in deps:
        visit(n)
    return level


def render_deps(data: dict) -> str:
    lv = waves(data)
    by_id = {i["id"]: i for i in data["issues"]}
    style = {"L": "laptop", "C": "cloud", "O": "owner"}
    out = ["# Dependencies and parallel work", "",
           "Generated from `scripts/project/backlog.json`. Do not edit by hand.", "",
           "## How to use this", "",
           "- An issue may start only when every issue it depends on is **closed**.",
           "- Issues in the same wave do not depend on each other and can run in parallel.",
           "- Exception: issues labelled `board` share the one Nexys A7 board and run one at a time,",
           "  in wave order. No deployed-system change (`phase:ops` on the laptop, L-17, L-18) during a board window.",
           "- Two contributors never take the same issue; claim it first (see WORKFLOW.md).",
           "- Red = laptop (Sprint L), green = cloud (Sprint C), purple = owner.", "",
           "## Graph", "", "```mermaid", "flowchart LR",
           "  classDef laptop fill:#f8d7da,stroke:#b60205",
           "  classDef cloud fill:#d4edda,stroke:#0e8a16",
           "  classDef owner fill:#e2d9f3,stroke:#5319e7"]
    for i in data["issues"]:
        t = i["title"].replace('"', "'")
        t = t if len(t) <= 48 else t[:45] + "..."
        out.append(f'  {i["id"].replace("-", "_")}["{i["id"]}: {t}"]:::{style[i["ms"]]}')
    for i in data["issues"]:
        for dep in i.get("depends", []):
            out.append(f'  {dep.replace("-", "_")} --> {i["id"].replace("-", "_")}')
    out += ["```", "", "## Parallel waves", "",
            "| Wave | Laptop (Sprint L) | Cloud (Sprint C) | Owner |", "|---|---|---|---|"]
    for w in range(max(lv.values()) + 1):
        cells = []
        for ms in ("L", "C", "O"):
            ids = [x for x in lv if lv[x] == w and by_id[x]["ms"] == ms]
            cells.append(", ".join(f"{x}{' (board)' if 'board' in by_id[x]['labels'] else ''}" for x in ids) or "-")
        out.append(f"| {w} | " + " | ".join(cells) + " |")
    out += ["", "## Dependency table", "",
            "| ID | Wave | Depends on | Unblocks |", "|---|---|---|---|"]
    rev: dict[str, list[str]] = {}
    for i in data["issues"]:
        for dep in i.get("depends", []):
            rev.setdefault(dep, []).append(i["id"])
    for i in sorted(data["issues"], key=lambda x: (lv[x["id"]], x["id"])):
        out.append(f"| {i['id']} | {lv[i['id']]} | {', '.join(i.get('depends', [])) or '-'} | "
                   f"{', '.join(rev.get(i['id'], [])) or '-'} |")
    # critical path: longest chain
    end = max(lv, key=lambda x: lv[x])
    chain = [end]
    while by_id[chain[-1]].get("depends"):
        chain.append(max(by_id[chain[-1]]["depends"], key=lambda x: lv[x]))
    out += ["", "## Critical path (longest chain)", "", " -> ".join(reversed(chain)), ""]
    return "\n".join(out)


def issue_labels(issue: dict) -> list[str]:
    labels = list(issue["labels"])
    exec_label = EXEC_LABEL[issue["ms"]]
    if exec_label not in labels:
        labels.insert(0, exec_label)
    return labels


def issue_title(issue: dict) -> str:
    return f"[{issue['id']}] {issue['title']}"


def issue_body(issue: dict, numbers: dict[str, int]) -> str:
    where = {
        "L": "**Sprint L - laptop required.** Needs the physical laptop (board, Vivado, deployed host, or laptop-only files).",
        "C": "**Sprint C - cloud.** Must not need the board, Vivado or the deployed host. If it turns out to, stop and move it to Sprint L.",
        "O": "**Owner action.** Only the owner can do this.",
    }[issue["ms"]]
    lines = [where, "", "### Goal", issue["goal"], "", "### Done when"]
    lines += [f"- [ ] {c}" for c in issue["done_when"]]
    deps = issue.get("depends", [])
    if deps:
        refs = [f"#{numbers[d]} ({d})" if d in numbers else d for d in deps]
        lines += ["", "### Depends on", ", ".join(refs)]
    if issue.get("notes"):
        lines += ["", "### Notes", issue["notes"]]
    lines += [
        "",
        "### Always applies",
        "Read `docs/process/WORKFLOW.md` and `docs/process/PR_ACCEPTANCE.md` before starting. "
        "A PR that does not meet every item of PR_ACCEPTANCE.md is not merged.",
        "",
        f"<!-- backlog-id:{issue['id']} -->",
    ]
    return "\n".join(lines)


def gh(args: list[str], dry: bool, capture: bool = True) -> str:
    if dry:
        print("DRY gh " + " ".join(args))
        return ""
    res = subprocess.run(["gh", *args], capture_output=capture, text=True)
    if res.returncode != 0:
        raise SystemExit(f"gh {' '.join(args)} failed:\n{res.stderr}")
    return res.stdout


def sync(data: dict, repo: str, dry: bool, update: bool) -> None:
    for lab in data["labels"]:
        gh(["label", "create", lab["name"], "--repo", repo, "--color", lab["color"],
            "--description", lab["description"], "--force"], dry)

    existing_ms = {} if dry else {
        m["title"]: m["number"] for m in json.loads(
            gh(["api", f"repos/{repo}/milestones?state=all&per_page=100"], dry))}  # REST only
    ms_title = {}
    for m in data["milestones"]:
        ms_title[m["key"]] = m["title"]
        if m["title"] not in existing_ms:
            gh(["api", f"repos/{repo}/milestones", "-f", f"title={m['title']}",
                "-f", f"description={m['description']}"], dry)

    ms_num = {} if dry else {
        m["title"]: m["number"] for m in json.loads(
            gh(["api", f"repos/{repo}/milestones?state=all&per_page=100"], dry))}

    existing: dict[str, int] = {}
    if not dry:
        page = 1
        while True:
            batch = json.loads(gh(["api", f"repos/{repo}/issues?state=all&per_page=100&page={page}"], dry))
            for it in batch:
                if "pull_request" not in it and it["title"].startswith("["):
                    existing[it["title"].split("]")[0] + "]"] = it["number"]
            if len(batch) < 100:
                break
            page += 1

    def payload(issue: dict, numbers: dict[str, int], with_title: bool) -> str:
        body = {"body": issue_body(issue, numbers), "labels": issue_labels(issue)}
        if not dry:
            body["milestone"] = ms_num[ms_title[issue["ms"]]]
        if with_title:
            body["title"] = issue_title(issue)
        return json.dumps(body)

    def api_json(method: str, path: str, doc: str) -> str:
        if dry:
            print(f"DRY gh api -X {method} {path}")
            return '{"number": 0}'
        res = subprocess.run(["gh", "api", "-X", method, path, "--input", "-"],
                             input=doc, capture_output=True, text=True)
        if res.returncode != 0:
            raise SystemExit(f"gh api {method} {path} failed:\n{res.stderr}")
        return res.stdout

    numbers: dict[str, int] = {k[1:-1]: v for k, v in existing.items()}
    # Pass 1: create missing issues (dependency numbers resolved in pass 2).
    for issue in data["issues"]:
        if f"[{issue['id']}]" in existing:
            continue
        out = api_json("POST", f"repos/{repo}/issues", payload(issue, numbers, True))
        if not dry:
            numbers[issue["id"]] = json.loads(out)["number"]
            print(f"created {issue['id']} -> #{numbers[issue['id']]}")
    # Pass 2: rewrite bodies so dependencies link to real issue numbers.
    for issue in data["issues"]:
        if issue["id"] not in numbers:
            continue
        if f"[{issue['id']}]" not in existing or update:
            api_json("PATCH", f"repos/{repo}/issues/{numbers[issue['id']]}",
                     payload(issue, numbers, True))
    print(f"done: {len(data['issues'])} backlog items, {len(numbers)} on GitHub")


def render_md(data: dict) -> str:
    out = ["# Backlog", "",
           f"Generated from `scripts/project/backlog.json` (as of {data['as_of']}). "
           "Do not edit by hand; edit the JSON and re-render.", "",
           f"> {data['source_note']}", ""]
    for m in data["milestones"]:
        items = [i for i in data["issues"] if i["ms"] == m["key"]]
        out += [f"## {m['title']} ({len(items)})", "", m["description"], "",
                "| ID | Title | Priority | Phase | Long-running | Depends on |",
                "|---|---|---|---|---|---|"]
        for i in items:
            prio = next((x for x in i["labels"] if x in ("P0", "P1", "P2")), "")
            phase = ", ".join(x.split(":")[1] for x in i["labels"] if x.startswith("phase:"))
            lr = "yes" if "long-running" in i["labels"] else ""
            out.append(f"| {i['id']} | {i['title']} | {prio} | {phase} | {lr} | "
                       f"{', '.join(i.get('depends', []))} |")
        out.append("")
    return "\n".join(out)


def main() -> int:
    p = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    p.add_argument("--backlog", type=Path, default=HERE / "backlog.json")
    p.add_argument("--repo", help="OWNER/NAME")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--update", action="store_true", help="also refresh existing issues")
    p.add_argument("--render-md", type=Path, help="write the backlog table to this path")
    a = p.parse_args()
    data = load_backlog(a.backlog)
    if a.render_md:
        a.render_md.write_text(render_md(data), encoding="utf-8")
        deps_path = a.render_md.with_name("DEPENDENCIES.md")
        deps_path.write_text(render_deps(data), encoding="utf-8")
        print(f"wrote {a.render_md} and {deps_path}")
    if a.repo:
        sync(data, a.repo, a.dry_run, a.update)
    elif not a.render_md:
        print("backlog.json valid:", len(data["issues"]), "items")
    return 0


if __name__ == "__main__":
    sys.exit(main())
