"""Cheat sheet for the Rules subpage (SPEC V64).

The keyword vocabulary is read out of `rule-compiler.js` itself so the sheet can
never drift into a second grammar. Parsed once per process and cached.
"""

import re
from functools import lru_cache
from pathlib import Path

from django.conf import settings

COMPILER_JS = Path(settings.BASE_DIR) / "controllers" / "rule-compiler" / "rule-compiler.js"

_ROW = re.compile(r"^'([^']+)'\s*:\s*(.+)$")


def _table(source, name):
    """`{'key': value, ...}` from a `const <name> = { ... };` block."""
    block = re.search(r"const %s = \{(.*?)\n\};" % name, source, re.S)
    if not block:
        raise ValueError(f"{name} table not found in {COMPILER_JS}")
    rows = {}
    for line in block.group(1).splitlines():
        line = line.split("//")[0].strip().rstrip(",")
        match = _ROW.match(line)
        if not match:
            continue
        key, value = match.group(1), match.group(2).strip()
        if value.startswith("'"):
            rows[key] = value.strip("'")
        elif value == "true":
            rows[key] = True
        else:
            rows[key] = int(value, 0)
    return rows


@lru_cache(maxsize=1)
def load_cheatsheet():
    source = COMPILER_JS.read_text(encoding="utf-8")
    actions = _table(source, "OPEN_BLOCK_KEYWORDS")
    api_names = _table(source, "KEYWORD_TO_API_MAP")
    arg_counts = _table(source, "MATCH_ARG_COUNTS")
    return {
        "actions": sorted(actions),
        "matches": [
            {"keyword": keyword, "args": count, "api": api_names.get(keyword)}
            for keyword, count in sorted(arg_counts.items())
        ],
        "ethertypes": sorted(_table(source, "ETHERTYPES")),
        "ip_protocols": sorted(set(_table(source, "IP_PROTOCOLS"))),
        "clauses": sorted(set(_table(source, "RESERVED_WORDS")) & {"not", "or", "and", "xor"}),
    }
