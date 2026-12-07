"""Input hash of a CI check: sha256 over the git blobs the check reads (scripts/ci/check_inputs.json).

Same hash = same inputs = an earlier green result may be reused. Reads git objects of REV, never the
working tree, so CRLF/autocrlf and untracked files cannot change it.

    python scripts/ci/inputs_hash.py <check> [--rev REV]
"""
import argparse
import hashlib
import json
import re
import subprocess
import sys
from pathlib import Path

DEFAULT = Path(__file__).with_name("check_inputs.json")
SCHEME = "inputs-hash-v2"  # bump to invalidate every earlier proof


def glob_match(pattern, path):
    """`**` crosses directories, `*` and `?` do not; `dir/**` matches everything under dir."""
    rx, i = "", 0
    while i < len(pattern):
        if pattern.startswith("**/", i):
            rx, i = rx + "(?:.*/)?", i + 3
        elif pattern.startswith("**", i):
            rx, i = rx + ".*", i + 2
        elif pattern[i] == "*":
            rx, i = rx + "[^/]*", i + 1
        elif pattern[i] == "?":
            rx, i = rx + "[^/]", i + 1
        else:
            rx, i = rx + re.escape(pattern[i]), i + 1
    return re.fullmatch(rx, path) is not None


def selected(check, path, manifest):
    spec = manifest[check]
    hit = any(glob_match(g, path) for g in spec["include"] + spec["pins"])
    return hit and not any(glob_match(g, path) for g in spec.get("exclude", []))


def digest(check, entries):
    h = hashlib.sha256(f"{SCHEME}\0{check}\0".encode())
    for path in sorted(entries):
        h.update(f"{path}\0{entries[path]}\n".encode())
    return h.hexdigest()


def _tree(rev, repo):
    out = subprocess.run(["git", "-C", str(repo or "."), "ls-tree", "-r", "-z", rev], capture_output=True, check=True).stdout
    tree = {}
    for rec in out.split(b"\0")[:-1]:
        meta, path = rec.split(b"\t", 1)
        mode, _, sha = meta.decode().split()
        tree[path.decode()] = f"{mode}:{sha}"  # the exec bit is part of the input
    return tree


CORPUS_SUFFIXES = (".py", ".yml", ".yaml", ".sh", ".cjs", ".json", ".toml", ".cfg", ".ini", ".txt", ".ps1")


def _corpus(tree, repo):
    """All source text at REV (not results/, not .md): a doc no source names cannot be read by a test."""
    shas = [s.split(":")[1] for p, s in tree.items() if p.endswith(CORPUS_SUFFIXES) and not p.startswith("results/")]
    out = subprocess.run(["git", "-C", str(repo or "."), "cat-file", "--batch"], input="".join(s + "\n" for s in shas).encode(), capture_output=True, check=True).stdout
    return out.decode("utf8", "ignore")


def _drop_unreferenced(spec, tree, entries, repo):
    globs = spec.get("exclude_unreferenced", [])
    if not globs:
        return entries
    corpus = None
    for p in list(entries):
        if p.startswith("results/") or not any(glob_match(g, p) for g in globs):
            continue
        corpus = corpus if corpus is not None else _corpus(tree, repo)
        if p.rsplit("/", 1)[-1] not in corpus:
            del entries[p]
    return entries


def inputs_hash(check, rev="HEAD", manifest=DEFAULT, repo=None):
    if not isinstance(manifest, dict):
        manifest = json.loads(Path(manifest).read_text())
    spec = manifest[check]  # KeyError for an unknown check
    tree = _tree(rev, repo)
    entries = {p: s for p, s in tree.items() if selected(check, p, manifest)}
    entries = _drop_unreferenced(spec, tree, entries, repo)
    for pin in spec["pins"]:
        entries.setdefault(pin, "MISSING")  # adding a missing pin later changes the hash
    entries["<manifest-entry>"] = hashlib.sha256(json.dumps(spec, sort_keys=True).encode()).hexdigest()
    return digest(check, entries)


def main(argv=None):
    ap = argparse.ArgumentParser()
    ap.add_argument("check")
    ap.add_argument("--rev", default="HEAD")
    a = ap.parse_args(argv)
    print(inputs_hash(a.check, a.rev))


if __name__ == "__main__":
    sys.exit(main())
