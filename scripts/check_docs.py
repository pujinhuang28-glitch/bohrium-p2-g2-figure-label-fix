#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""check_docs.py - verify that every command / --flag in SKILL.md and README.md
exists verbatim in the corresponding script's `--help`.

Usage:
    python scripts/check_docs.py [--root SUBMISSION_DIR] [--json] [--self-test] [--version]

Exit code 0 when all checks pass, 1 otherwise. Standard library only.
"""
from __future__ import annotations

import sys

sys.dont_write_bytecode = True

import argparse
import json
import os
import re
import shlex
import subprocess
from pathlib import Path

VERSION = "1.0.0"
FLAG_RE = re.compile(r"(?<![\w-])--[a-z][a-z0-9-]*")
SHORT_H_RE = re.compile(r"(?<![\w-])-h\b")
SCRIPT_TOKEN_RE = re.compile(r"(?:python3?|py)?\s*([^\s`'\"]*?scripts/[A-Za-z0-9_]+\.py)([^`\n]*)")
BARE_SCRIPT_RE = re.compile(r"(?<![\w/.-])(scripts/[A-Za-z0-9_]+\.py)([^\n`]*)")


def parse_flags(help_text: str) -> set:
    return set(FLAG_RE.findall(help_text or "")) | ({"-h"} if SHORT_H_RE.search(help_text or "") else set())


def run_help(script: Path, subcommand=None, timeout: int = 30) -> tuple:
    args = [sys.executable, "-B", str(script)]
    if subcommand:
        args.append(subcommand)
    args.append("--help")
    env = dict(os.environ)
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    env["PYTHONUTF8"] = "1"
    proc = subprocess.run(args, capture_output=True, text=True, encoding="utf-8", errors="replace", env=env, timeout=timeout)
    return proc.stdout + proc.stderr, proc.returncode


def extract_commands(text: str, scripts_dir: Path, known_subcommands=None) -> list:
    """Return [{line, script, subcommand, flags, text}] for command-like lines/spans."""
    known_subcommands = known_subcommands or {}
    commands = []
    for i, line in enumerate(text.splitlines(), 1):
        for m in SCRIPT_TOKEN_RE.finditer(line):
            script_part = m.group(1)
            rest = m.group(2) or ""
            # cut at a closing backtick or shell comment marker
            rest = rest.split("`")[0]
            if " #" in rest:
                rest = rest.split(" #")[0]
            try:
                tokens = shlex.split(rest)
            except ValueError:
                tokens = rest.split()
            script_name = Path(script_part).name
            subs = known_subcommands.get(script_name, set())
            sub = None
            for t in tokens:
                if t in subs:
                    sub = t
                    break
            flags = set()
            for t in tokens:
                if t.startswith("--"):
                    flags.add(t.split("=", 1)[0])
                elif t == "-h":
                    flags.add("-h")
            commands.append({"line": i, "script": script_name, "script_token": script_part,
                             "subcommand": sub, "flags": sorted(flags), "text": m.group(0).strip()[:200]})
    return commands


def parse_frontmatter(text: str) -> dict:
    if not text.startswith("---"):
        return {}
    end = text.find("\n---", 3)
    if end < 0:
        return {}
    out = {}
    for line in text[3:end].splitlines():
        if not line or line.startswith((" ", "\t", "#")) or ":" not in line:
            continue
        k, v = line.split(":", 1)
        out[k.strip()] = v.strip().strip("'\"")
    return out


def check(root: Path, quiet=False) -> dict:
    root = Path(root).resolve()
    scripts_dir = root / "scripts"
    report = {"root": str(root), "files": [], "commands": [], "errors": [], "warnings": [], "checks": 0, "passed": 0}
    errors = report["errors"]

    def err(msg):
        errors.append(msg)

    def ok():
        report["passed"] += 1

    # scripts and their subcommands
    known_subcommands = {}
    script_help = {}
    for name in ("g2_skill.py", "g2_core.py", "check_docs.py"):
        script = scripts_dir / name
        if not script.is_file():
            err("script not found: scripts/%s" % name)
            continue
        if name == "g2_skill.py":
            known_subcommands[name] = {"prepare", "finalize"}
        else:
            known_subcommands[name] = set()
        text, code = run_help(script)
        if code != 0:
            err("%s --help exited %s" % (name, code))
        script_help[("__top__", name)] = parse_flags(text)
        for sub in known_subcommands[name]:
            stext, scode = run_help(script, sub)
            if scode != 0:
                err("%s %s --help exited %s" % (name, sub, scode))
            script_help[(sub, name)] = parse_flags(stext)

    all_allowed = set()
    for flags in script_help.values():
        all_allowed |= flags

    docs = ["SKILL.md", "README.md"]
    for doc_name in docs:
        doc_path = root / doc_name
        report["checks"] += 1
        if not doc_path.is_file():
            if doc_name == "SKILL.md":
                err("%s is missing" % doc_name)
            else:
                report["warnings"].append("%s is missing" % doc_name)
            continue
        text = doc_path.read_text(encoding="utf-8")
        report["files"].append(doc_name)
        ok()
        # frontmatter
        if doc_name == "SKILL.md":
            report["checks"] += 1
            fm = parse_frontmatter(text)
            if not fm.get("name") or not fm.get("description"):
                err("SKILL.md frontmatter must contain non-empty name and description")
            elif len(fm.get("description", "")) < 20:
                err("SKILL.md description is too short to state trigger conditions")
            else:
                ok()
        # commands
        cmds = extract_commands(text, scripts_dir, known_subcommands)
        for cmd in cmds:
            report["checks"] += 1
            report["commands"].append({"doc": doc_name, **cmd})
            key = (cmd["subcommand"], cmd["script"])
            allowed = set(script_help.get(("__top__", cmd["script"]), set()))
            if cmd["subcommand"]:
                allowed |= set(script_help.get((cmd["subcommand"], cmd["script"]), set()))
            if cmd["script"] not in known_subcommands:
                err("%s:%d references unknown script %s" % (doc_name, cmd["line"], cmd["script"]))
                continue
            bad = [f for f in cmd["flags"] if f not in allowed]
            if bad:
                err("%s:%d command uses flag(s) not in %s %s --help: %s | %s"
                    % (doc_name, cmd["line"], cmd["script"], cmd["subcommand"] or "", ", ".join(bad), cmd["text"]))
            else:
                ok()
        # every --flag token anywhere in SKILL.md must exist in at least one --help
        if doc_name == "SKILL.md":
            report["checks"] += 1
            tokens = set(FLAG_RE.findall(text))
            bad_any = sorted(t for t in tokens if t not in all_allowed)
            if bad_any:
                err("SKILL.md mentions --flag(s) that no script --help declares: %s" % ", ".join(bad_any))
            else:
                ok()
    return report


def print_report(report: dict):
    print("docs-command check: root=%s" % report["root"])
    print("files: %s" % (", ".join(report["files"]) or "none"))
    print("commands found: %d" % len(report["commands"]))
    for cmd in report["commands"]:
        print("  %s:%d  %s %s %s" % (cmd["doc"], cmd["line"], cmd["script"], cmd["subcommand"] or "",
                                     " ".join(cmd["flags"]) or "(no flags)"))
    for w in report["warnings"]:
        print("[WARN] " + w)
    for e in report["errors"]:
        print("[ERROR] " + e)
    print("result: %d/%d checks passed, %d error(s), %d warning(s)"
          % (report["passed"], report["checks"], len(report["errors"]), len(report["warnings"])))


def self_test() -> int:
    checks = []

    def ok(name, cond):
        checks.append((name, bool(cond)))

    help_text = "usage: demo.py [-h] [--version] [--self-test] {prepare,finalize}\noptions:\n  --version\n  --self-test\n"
    flags = parse_flags(help_text)
    ok("parse_flags basic", {"--version", "--self-test", "-h"} <= flags)
    sub_help = "usage: demo.py prepare [-h] [--input INPUT] [--work WORK] [--labels-file LABELS_FILE]\n"
    ok("parse_flags subcommand", {"--input", "--work", "--labels-file", "-h"} <= parse_flags(sub_help))
    fake_doc = "run `python /skills/weekly-skill/scripts/g2_skill.py prepare --input /input --labels-file /tmp/x.json`\n"
    cmds = extract_commands(fake_doc, Path("."), {"g2_skill.py": {"prepare", "finalize"}})
    ok("extract command", len(cmds) == 1 and cmds[0]["script"] == "g2_skill.py" and cmds[0]["subcommand"] == "prepare")
    ok("extract flags", set(cmds[0]["flags"]) == {"--input", "--labels-file"})
    fake_bad = "run `python scripts/check_docs.py --bogus`\n"
    cmds2 = extract_commands(fake_bad, Path("."), {"check_docs.py": set()})
    ok("extract bad flag", len(cmds2) == 1 and cmds2[0]["flags"] == ["--bogus"])
    fm = parse_frontmatter("---\nname: x\ndescription: y\n---\n\nbody\n")
    ok("frontmatter", fm.get("name") == "x" and fm.get("description") == "y")

    # run the real check when the package is complete
    root = Path(__file__).resolve().parent.parent
    if (root / "SKILL.md").is_file() and (root / "README.md").is_file() and (root / "scripts" / "g2_skill.py").is_file():
        rep = check(root)
        ok("real docs check", not rep["errors"])
        if rep["errors"]:
            for e in rep["errors"]:
                print("DOCS FAIL: " + e)
    else:
        print("SELF-TEST note: docs/scripts incomplete, only unit checks were run")
    passed = sum(1 for _, c in checks if c)
    for name, c in checks:
        if not c:
            print("SELFTEST FAIL: %s" % name)
    print("SELF-TEST %s check_docs %s (%d/%d checks passed)"
          % ("OK" if passed == len(checks) else "FAILED", VERSION, passed, len(checks)))
    return 0 if passed == len(checks) else 1


def main(argv=None) -> int:
    try:
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    except Exception:
        pass
    ap = argparse.ArgumentParser(
        prog="check_docs.py",
        description="Verify that every documented command and --flag exists verbatim in the corresponding script --help.")
    ap.add_argument("--root", default=None, help="submission root directory (default: parent of the scripts directory)")
    ap.add_argument("--json", action="store_true", help="print the report as JSON")
    ap.add_argument("--self-test", action="store_true", help="run the built-in self-test and exit")
    ap.add_argument("--version", action="store_true", help="print the version and exit")
    args = ap.parse_args(argv)
    if args.version:
        print("check_docs %s" % VERSION)
        return 0
    if args.self_test:
        return self_test()
    root = Path(args.root).resolve() if args.root else Path(__file__).resolve().parent.parent
    rep = check(root)
    if args.json:
        print(json.dumps(rep, ensure_ascii=False, indent=2))
    else:
        print_report(rep)
    return 0 if not rep["errors"] else 1


if __name__ == "__main__":
    sys.exit(main())
