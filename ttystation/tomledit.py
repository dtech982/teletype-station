"""Changing a few values in a TOML file while keeping its comments and layout.

Setup uses this to fill in config.toml, which people also edit by hand, so it
must not reformat the file or lose notes written in it.
"""

from __future__ import annotations

import re
import tomllib

from .calibration import toml_value

_HEADER = re.compile(r"^\s*\[\s*([A-Za-z0-9_.-]+)\s*\]\s*(#.*)?$")
_ARRAY_HEADER = re.compile(r"^\s*\[\[")


def _key_line(key: str) -> re.Pattern:
    return re.compile(rf"^(\s*{re.escape(key)}\s*=\s*)(.*?)(\s+#.*)?$")


def update_toml(text: str, updates: dict[tuple[str, str], object]) -> str:
    """Set section.key = value for each update. Replaces the value where the
    key already is (keeping a trailing comment), adds the key to its section
    otherwise, and adds the section at the end if it is missing. The result
    is checked by reading it back."""
    lines = text.splitlines()
    for (section, key), value in updates.items():
        rendered = toml_value(value)
        current, last_in_section, header_at, done = None, None, None, False
        for i, line in enumerate(lines):
            header = _HEADER.match(line)
            if header:
                current = header.group(1)
                if current == section:
                    header_at = last_in_section = i
                continue
            if _ARRAY_HEADER.match(line):
                current = None  # [[news.feeds]] and the like: not a plain section
                continue
            if current != section:
                continue
            match = _key_line(key).match(line)
            if match:
                comment = (match.group(3) or "").lstrip()
                new = f"{match.group(1)}{rendered}"
                if comment:  # keep the comment in its column when there is room
                    column = len(line) - len(comment)
                    new = new.ljust(column) if len(new) < column else new + "  "
                lines[i] = new + comment
                done = True
                break
            if line.strip():
                last_in_section = i
        if done:
            continue
        if header_at is not None:
            lines.insert(last_in_section + 1, f"{key} = {rendered}")
        else:
            if lines and lines[-1].strip():
                lines.append("")
            lines += [f"[{section}]", f"{key} = {rendered}"]
    result = "\n".join(lines) + "\n"
    data = tomllib.loads(result)  # raises if something went wrong: nothing is written
    for (section, key), value in updates.items():
        if data.get(section, {}).get(key) != value:
            raise ValueError(f"could not set {section}.{key}")
    return result
