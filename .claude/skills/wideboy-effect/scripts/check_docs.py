#!/usr/bin/env python
"""Check effect docs, tests and screenshots are in sync with EFFECTS.

Checks:
  - README.md effect count in 3 places, docs/config.md heading count, and the
    hard-coded counts in tests/test_effects.py all equal len(EFFECTS)
  - every effect has a README section (found via its screenshot link) whose
    "Tags: ... Palette: ..." line matches the effect's metadata
  - every effect has docs/screenshots/<name>.png
  - docs/config.md effects table matches get_effect_metadata() (sorted tags)
  - docs/config.md "Available tags" list equals the union of built-in tags
Warns (no failure) when README sections or config.md rows are not alphabetical.

Usage (from the repo root):
    .venv/bin/python .claude/skills/wideboy-effect/scripts/check_docs.py
"""

from __future__ import annotations

import re
import sys
from pathlib import Path

from wideboy.backgrounds.procedural import EFFECTS
from wideboy.backgrounds.procedural._registry import set_extra_tags

ROOT = Path.cwd()
# Tests in tests/test_effects.py that hard-code len(EFFECTS)
COUNT_TESTS = (
    "test_effects_count",
    "test_get_effects_by_tags_empty",
    "test_get_effects_by_tags_none",
    "test_get_effect_metadata",
)
errors: list[str] = []
warnings: list[str] = []


def err(msg: str) -> None:
    errors.append(msg)


def check_counts(n: int, readme: str, config: str, tests: str) -> None:
    patterns = [
        ("README intro", readme, r"(\d+) procedural background effects"),
        ("README features bullet", readme, r"\*\*(\d+) procedural effects\*\*"),
        ("README layout comment", readme, r"procedural \((\d+) effects\)"),
        ("docs/config.md heading", config, r"#### Available effects \((\d+)\)"),
    ]
    for label, text, pat in patterns:
        found = re.findall(pat, text)
        if not found:
            err(f"{label}: pattern {pat!r} not found")
        for v in found:
            if int(v) != n:
                err(f"{label}: says {v}, EFFECTS has {n}")
    for fn in COUNT_TESTS:
        m = re.search(rf"def {fn}\(\):\n(?:    .*\n)*?    assert len\(\w+\) == (\d+)", tests)
        if not m:
            err(f"tests/test_effects.py: count assert in {fn}() not found")
        elif int(m.group(1)) != n:
            err(f"tests/test_effects.py: {fn}() asserts {m.group(1)}, EFFECTS has {n}")


def check_readme(readme: str) -> None:
    sections = re.split(r"^### ", readme, flags=re.M)[1:]
    seen: dict[str, str] = {}
    titles: list[str] = []
    for sec in sections:
        title = sec.splitlines()[0].strip()
        m = re.search(r"!\[[^\]]*\]\(docs/screenshots/([\w-]+)\.png\)", sec)
        if not m:
            continue
        name = m.group(1)
        seen[name] = sec
        titles.append(title)
        if name not in EFFECTS:
            err(f"README: section {title!r} documents unknown effect {name!r}")
            continue
        effect = EFFECTS[name]
        tm = re.search(r"Tags: ((?:`[^`]+`(?:, )?)+)\. Palette: `([^`]+)`", sec)
        if not tm:
            err(f"README {title!r}: missing 'Tags: `a`, `b`. Palette: `p`.' line")
            continue
        tags = set(re.findall(r"`([^`]+)`", tm.group(1)))
        if tags != set(effect.tags):
            err(f"README {title!r}: tags {sorted(tags)} != effect tags {sorted(effect.tags)}")
        if tm.group(2) != effect.default_palette:
            err(
                f"README {title!r}: palette {tm.group(2)!r} != "
                f"default_palette {effect.default_palette!r}"
            )
    for name in sorted(set(EFFECTS) - set(seen)):
        err(f"README: no section with ![{name}](docs/screenshots/{name}.png)")
    if titles != sorted(titles, key=str.lower):
        out = [f"{a} > {b}" for a, b in zip(titles, titles[1:]) if a.lower() > b.lower()]
        warnings.append(f"README sections not alphabetical: {', '.join(out)}")


def check_screenshots() -> None:
    for name in sorted(EFFECTS):
        if not (ROOT / "docs" / "screenshots" / f"{name}.png").exists():
            err(f"missing docs/screenshots/{name}.png (run scripts/capture_effects.py {name})")


def check_config(config: str) -> None:
    sec = re.search(r"#### Available effects.*?(?=\n#)", config, flags=re.S)
    if not sec:
        err("docs/config.md: 'Available effects' section not found")
        return
    rows = re.findall(r"^\| ([\w-]+) \| ([^|]*) \| ([\w-]+) \|$", sec.group(0), flags=re.M)
    table = {name: (tags.strip(), pal) for name, tags, pal in rows if name != "Effect"}
    for name, effect in EFFECTS.items():
        want = (", ".join(sorted(effect.tags)), effect.default_palette)
        got = table.get(name)
        if got is None:
            row = f"| {name} | {want[0]} | {want[1]} |"
            err(f"docs/config.md: no table row for {name!r}; want {row}")
        elif got != want:
            err(f"docs/config.md: row {name!r} is {got}, want {want}")
    for name in sorted(set(table) - set(EFFECTS)):
        err(f"docs/config.md: table row for unknown effect {name!r}")
    names = list(table)
    if names != sorted(names):
        out = [f"{a} > {b}" for a, b in zip(names, names[1:]) if a > b]
        warnings.append(f"docs/config.md effects table not alphabetical: {', '.join(out)}")

    m = re.search(r"#### Available tags\s*\n\s*\n(.+?)\n\s*\n", config, flags=re.S)
    if not m:
        err("docs/config.md: 'Available tags' section not found")
        return
    listed = set(re.findall(r"`([^`]+)`", m.group(1)))
    actual = {t for e in EFFECTS.values() for t in e.tags}
    if listed != actual:
        missing, extra = sorted(actual - listed), sorted(listed - actual)
        err(f"docs/config.md 'Available tags': missing {missing}, extra {extra}")


def main() -> None:
    set_extra_tags({})  # built-in tags only
    readme = (ROOT / "README.md").read_text()
    config = (ROOT / "docs" / "config.md").read_text()
    tests = (ROOT / "tests" / "test_effects.py").read_text()
    n = len(EFFECTS)

    check_counts(n, readme, config, tests)
    check_readme(readme)
    check_screenshots()
    check_config(config)

    for w in warnings:
        print(f"warning: {w}")
    for e in errors:
        print(f"error: {e}")
    if errors:
        sys.exit(f"{len(errors)} problem(s) found")
    print(f"OK: docs, tests and screenshots in sync with {n} effects")


if __name__ == "__main__":
    main()
