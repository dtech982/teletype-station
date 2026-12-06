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


def _value_end(lines: list[str], start: int, first: str) -> int:
    """The last line of a value that starts on line start with text first:
    an array or inline table may run over several lines."""
    depth, quote, i, text = 0, None, start, first
    while True:
        escaped = False
        for ch in text:
            if quote:
                if escaped:
                    escaped = False
                elif ch == "\\" and quote == '"':
                    escaped = True
                elif ch == quote:
                    quote = None
            elif ch in "\"'":
                quote = ch
            elif ch == "#":
                break  # a comment: the rest of the line does not count
            elif ch in "[{":
                depth += 1
            elif ch in "]}":
                depth -= 1
        if depth <= 0 or i + 1 >= len(lines):
            return i
        i += 1
        text = lines[i]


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
                end = _value_end(lines, i, line[len(match.group(1)):])
                if end > i:  # a value over several lines: written again on one
                    del lines[i + 1:end + 1]
                    match = _key_line(key).match(f"{match.group(1)}x")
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


def replace_array_tables(text: str, name: str, tables: list[dict]) -> str:
    """Write the [[name]] tables (e.g. news.feeds) anew: the old ones are
    removed and the new ones added where the first one was, or at the end."""
    lines = text.splitlines()
    out: list[str] = []
    at = None
    skipping = False
    header = re.compile(rf"^\s*\[\[\s*{re.escape(name)}\s*\]\]\s*(#.*)?$")
    for line in lines:
        if header.match(line):
            skipping = True
            at = len(out) if at is None else at
            continue
        if skipping:
            if line.strip() == "" or ("=" in line and not line.lstrip().startswith("#")):
                continue  # the table's keys, and the blank lines between tables
            skipping = False  # a comment or another section ends them
        out.append(line)
    block: list[str] = []
    for table in tables:
        block.append(f"[[{name}]]")
        block += [f"{k} = {toml_value(v)}" for k, v in table.items()]
        block.append("")
    if at is None:
        if out and out[-1].strip():
            out.append("")
        at = len(out)
    if at < len(out) and block:
        out[at:at] = block
    else:
        out[at:at] = block[:-1] if block else block
    result = "\n".join(out).rstrip("\n") + "\n"
    data = tomllib.loads(result)  # raises if something went wrong: nothing is written
    got = data
    for part in name.split("."):
        got = got.get(part, {}) if isinstance(got, dict) else {}
    if (got or []) != tables:
        raise ValueError(f"could not write {name}")
    return result
