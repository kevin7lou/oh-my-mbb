#!/usr/bin/env python3
"""Link this checkout's five skills into local agent directories. No dependencies.

    python3 scripts/install_skills.py --dry-run
    python3 scripts/install_skills.py --targets gemini,claude codex --skip-conflicts
    python3 scripts/install_skills.py --uninstall --targets codex

Only direct links to the matching skill in this checkout belong to us. An install
never replaces a path. An uninstall never deletes a directory or follows a link.
"""
from __future__ import annotations

import argparse
import os
import stat
import sys
from pathlib import Path

SOURCE = Path(__file__).resolve().parents[1] / "skills"
SKILLS = ("mbb", "mbb-exhibit", "mbb-story", "mbb-sop", "mbb-distill")
TARGETS = {
    "gemini": ".gemini/config/skills",
    "claude": ".claude/skills",
    "codex": ".codex/skills",
}
ALIASES = {"antigravity": "gemini", "claude-code": "claude"}


def parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0], allow_abbrev=False)
    parser.add_argument("--dry-run", action="store_true", help="Preflight only. Write nothing.")
    parser.add_argument("--uninstall", action="store_true", help="Remove only this checkout's links.")
    parser.add_argument("--skip-conflicts", action="store_true",
                        help="Leave foreign paths untouched and continue with other links.")
    parser.add_argument("--targets", nargs="+", action="extend", metavar="NAME",
                        help="gemini (antigravity), claude, codex or all (default). "
                             "Separate names by commas or spaces.")
    args = parser.parse_args()
    selected = {}
    for group in args.targets or ["all"]:
        for raw in group.split(","):
            key = raw.strip().lower()
            key = ALIASES.get(key, key)
            if key == "all":
                selected.update(TARGETS)
            elif key in TARGETS:
                selected[key] = TARGETS[key]
            else:
                parser.error(f"unknown target {raw!r} (choose gemini, claude, codex or all)")
    args.targets = selected
    return args


def blocked_root(root: Path) -> Path | None:
    """Find a non-directory or broken link blocking creation of a skills root."""
    for parent in (root, *root.parents):
        try:
            mode = parent.stat().st_mode
        except NotADirectoryError:
            continue
        except FileNotFoundError:
            if parent.is_symlink():
                return parent
            continue
        return None if stat.S_ISDIR(mode) else parent
    return root


def state(destination: Path, source: Path) -> str:
    # lstat sees dangling links. Never infer ownership from a basename, marker
    # file, or a foreign chain of symlinks whose final target happens to match.
    try:
        mode = destination.lstat().st_mode
    except FileNotFoundError:
        return "absent"
    if stat.S_ISLNK(mode):
        target = os.readlink(destination)
        if target == str(source) or target == os.path.relpath(source, destination.parent.resolve()):
            return "owned"
    return "foreign"


def main() -> int:
    args = parse_args()
    action = "unlink" if args.uninstall else "link"
    expected = "owned" if args.uninstall else "absent"
    errors = conflicts = changed = 0
    plan = []
    print(f"oh-my-mbb | {len(SKILLS)} skills | {', '.join(SKILLS)}")
    if not args.uninstall:
        for name in SKILLS:
            entry = SOURCE / name / "SKILL.md"
            if not entry.is_file() or entry.is_symlink() or entry.parent.is_symlink():
                print(f"ERROR invalid or missing source: {entry}", file=sys.stderr)
                errors += 1

    # Inspect every selected platform before creating even the first directory.
    for platform, relative in args.targets.items():
        root = Path.home() / relative
        pending = unchanged = blocked = 0
        try:
            obstacle = blocked_root(root)
            if obstacle:
                print(f"CONFLICT {obstacle} blocks target directory")
                blocked = len(SKILLS)
            else:
                for name in SKILLS:
                    destination, source = root / name, SOURCE / name
                    status = state(destination, source)
                    if status == "foreign":
                        print(f"CONFLICT {destination} is not a link owned by this checkout")
                        blocked += 1
                    elif status == expected:
                        plan.append((destination, source))
                        pending += 1
                    else:
                        unchanged += 1
        except (OSError, RuntimeError) as exc:
            print(f"ERROR inspecting {root}: {exc}", file=sys.stderr)
            errors += 1
        conflicts += blocked
        print(f"Preflight {platform} {root} | {action}={pending} unchanged={unchanged} conflicts={blocked}")

    if errors or (conflicts and not args.skip_conflicts):
        print(f"Aborted | conflicts={conflicts} errors={errors} writes=0")
        return 1
    if args.dry_run:
        print(f"Dry run | planned={len(plan)} skipped={conflicts} errors=0 writes=0")
        return 0

    for destination, source in plan:
        try:
            if not args.uninstall:
                destination.parent.mkdir(parents=True, exist_ok=True)
            # Recheck ownership after preflight, including aliased platform roots.
            status = state(destination, source)
            if status == "foreign":
                print(f"CONFLICT {destination} changed after preflight", file=sys.stderr)
                if not args.skip_conflicts:
                    return 1
                conflicts += 1
                continue
            if status != expected:
                continue
            if args.uninstall:
                destination.unlink()
            else:
                destination.symlink_to(source, target_is_directory=True)
            changed += 1
        except (OSError, RuntimeError) as exc:
            print(f"ERROR {action} {destination}: {exc}", file=sys.stderr)
            errors += 1

    print(f"Finished | {action}={changed} skipped={conflicts} errors={errors}")
    return int(errors != 0)


if __name__ == "__main__":
    raise SystemExit(main())
