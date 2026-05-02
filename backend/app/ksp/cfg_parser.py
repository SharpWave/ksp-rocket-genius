"""KSP .cfg parser.

The KSP config format is:
    NODE_NAME { (KEY = VALUE | NODE)* }
with `//` as a line comment. We parse it into a CfgNode tree that preserves
repeated keys (e.g. atmosphereCurve has many `key = ...` lines).

We deliberately ignore Module Manager patch syntax (`@PART[...]`, `+PART`,
`!RESOURCE`, etc.) for v1 — those nodes are kept in the tree but the catalog
builder filters to top-level nodes whose name is a plain identifier.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class CfgNode:
    name: str
    values: dict[str, list[str]] = field(default_factory=dict)
    children: list["CfgNode"] = field(default_factory=list)

    def get_one(self, key: str) -> str | None:
        v = self.values.get(key)
        return v[0] if v else None

    def get_float(self, key: str, default: float | None = None) -> float | None:
        s = self.get_one(key)
        if s is None:
            return default
        try:
            return float(s)
        except ValueError:
            return default

    def find_all(self, name: str) -> list["CfgNode"]:
        return [c for c in self.children if c.name == name]

    def find_first(self, name: str) -> "CfgNode | None":
        for c in self.children:
            if c.name == name:
                return c
        return None


class CfgParseError(Exception):
    pass


_WS = " \t\r\n"


def _strip_comment(line: str) -> str:
    """Remove `// comment` from a line, preserving everything before."""
    i = line.find("//")
    if i == -1:
        return line
    return line[:i]


def parse(text: str) -> list[CfgNode]:
    """Parse a .cfg file into a list of top-level nodes."""
    # Tokenize: strip comments line by line, then walk char by char.
    # Comments can appear mid-line (e.g. `mass = 0.25 // comment`) so we
    # strip per-line first.
    cleaned = "\n".join(_strip_comment(ln) for ln in text.splitlines())
    parser = _Parser(cleaned)
    nodes: list[CfgNode] = []
    while True:
        parser.skip_ws()
        if parser.eof():
            break
        node = parser.parse_node()
        if node is not None:
            nodes.append(node)
    return nodes


class _Parser:
    def __init__(self, text: str) -> None:
        self.text = text
        self.pos = 0

    def eof(self) -> bool:
        return self.pos >= len(self.text)

    def peek(self) -> str:
        return self.text[self.pos] if self.pos < len(self.text) else ""

    def advance(self) -> str:
        c = self.text[self.pos]
        self.pos += 1
        return c

    def skip_ws(self) -> None:
        while self.pos < len(self.text) and self.text[self.pos] in _WS:
            self.pos += 1

    def read_ident(self) -> str:
        # An identifier (node name or key) can include letters, digits,
        # underscores, dashes, and `@`/`+`/`!`/`[]:` for Module Manager.
        # We accept all non-whitespace, non-{}=, characters.
        start = self.pos
        while self.pos < len(self.text):
            c = self.text[self.pos]
            if c in _WS or c in "{}=":
                break
            self.pos += 1
        return self.text[start : self.pos]

    def read_value_to_eol(self) -> str:
        # After `=`, the value runs to end of line OR to a brace, whichever
        # comes first. Some cfgs use single-line constructs like
        # `IDENT { name = Foo }` and we must not eat the closing brace.
        start = self.pos
        while self.pos < len(self.text) and self.text[self.pos] not in "\n{}":
            self.pos += 1
        return self.text[start : self.pos].strip()

    def parse_node(self) -> CfgNode | None:
        self.skip_ws()
        if self.eof():
            return None
        name = self.read_ident()
        if not name:
            # Stray character; skip.
            if not self.eof():
                self.advance()
            return None
        self.skip_ws()
        if self.eof() or self.peek() != "{":
            # Top-level identifier without a body — skip (tolerate junk).
            return None
        self.advance()  # consume '{'
        node = CfgNode(name=name)
        self._parse_body(node)
        return node

    def _parse_body(self, node: CfgNode) -> None:
        while True:
            self.skip_ws()
            if self.eof():
                raise CfgParseError(f"Unterminated node '{node.name}'")
            c = self.peek()
            if c == "}":
                self.advance()
                return
            ident = self.read_ident()
            if not ident:
                # Defensive: shouldn't happen given the checks above.
                self.advance()
                continue
            self.skip_ws()
            if self.peek() == "=":
                self.advance()
                # Skip leading spaces but stay on the same line.
                while self.pos < len(self.text) and self.text[self.pos] in " \t":
                    self.pos += 1
                value = self.read_value_to_eol()
                node.values.setdefault(ident, []).append(value)
            elif self.peek() == "{":
                self.advance()
                child = CfgNode(name=ident)
                self._parse_body(child)
                node.children.append(child)
            else:
                # Tolerate odd input.
                continue


def parse_file(path: Path | str) -> list[CfgNode]:
    """Read and parse a .cfg file, swallowing UTF-8 BOMs and decode errors."""
    p = Path(path)
    raw = p.read_bytes()
    # KSP cfgs are UTF-8 (sometimes with BOM); some mods slip in latin-1.
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("latin-1")
    return parse(text)
