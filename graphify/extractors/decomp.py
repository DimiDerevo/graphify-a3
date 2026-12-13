"""Extractor for decompiled code: the pseudo-C that Ghidra exports.

A Ghidra export is a ``.c`` file with many functions. A marker line comes before each function::

    // ######## FUN_140f29740 rva 0xf29740

``is_ghidra_c(head)`` finds this marker in the first bytes of a ``.c`` file, and the dispatch of
``extract.py`` then sends the file here instead of to the plain C extractor.

The extractor cuts the file at the markers and parses each function with tree-sitter-c on its
own. Before the parse, it changes the C++ names of Ghidra (``GameType::vftable``,
``enf::CThread::ParamsMethod<class_X>::vftable``) to identifiers of the same length, because the
C grammar does not know ``::`` and templates. So a syntax error stays in one function, and the
byte positions do not change.

For each function it gives:

- a node with the id of the bare function name (``FUN_140014680`` -> ``fun_140014680``), so a call
  in one file finds its function in another file. The node has ``rva`` and ``address``;
- ``calls`` edges to the functions that it calls by name, and ``references`` edges (context
  ``pointer``) to the functions that it uses as a value (``*(code **)(p + 8) = FUN_14014c0a4``);
- one ``reads_field`` or ``writes_field`` edge to a node ``offset:0x35c`` for each constant
  offset that it reads or writes through a pointer (``*(float *)(param_1 + 0x35c)``,
  ``param_1[3]``). A function that reads and writes the offset gets ``writes_field``. The edge
  has ``access`` (``read``, ``write`` or ``read,write``) and ``cast``: the types of the access
  (``float``). The offset is in bytes: the extractor multiplies the index by the size of the
  pointed type when the base is a typed pointer;
- ``uses_string`` edges to a node ``str:<text>`` for each string literal, and for each Ghidra
  string label (``s_muzzleImpulseFactor_1418a2b30``, ``u_...``);
- ``uses_global`` edges to a node for each global data label (``DAT_141a902d0``,
  ``_DAT_141c5a734``, ``PTR_PTR_1420880c8``). The node has ``address`` and ``rva``.

The per-file result always has all of these (the AST cache keeps the full result).
``decomp_project_pass`` at the end of ``extract()`` applies the options of ``.graphifyrc``:

``decomp_nodes=fields,strings,globals``
    The kinds of data nodes to add (default: none). ``all`` adds the three kinds. Without this
    key the graph has only the functions, their calls and references, and the RVA.
``decomp_min_offset=0x100``
    The smallest field offset that gets a node (default ``0x100``). A small offset is in nearly
    every struct, and its node becomes a false hub. ``0`` keeps all offsets but 0.
``decomp_ids=name|file``
    ``name`` (default): the id of a function is its bare name. ``file``: the id has the file
    prefix (``fn_00010000_fun_140014680``), as in the plain C extractor. In ``file`` mode a call
    to a function of another file finds its target only when both files are in the same run
    (a full build, not an incremental update of one file).
"""

from __future__ import annotations

import hashlib
import logging
import re
from pathlib import Path

from graphify.extractors.base import _file_stem, _make_id

_LOG = logging.getLogger(__name__)

MARKER = re.compile(rb"^// ######## (\S+) rva (0x[0-9a-fA-F]+)[ \t]*\r?$", re.M)
_HEAD_MARKER = re.compile(rb"^// ######## \S+ rva 0x[0-9a-fA-F]+", re.M)

# FUN_140014680, thunk_FUN_140014680: functions without a symbol name.
_FUNC_LABEL = re.compile(r"^(?:thunk_)?FUN_[0-9a-fA-F]{6,16}$")
# s_muzzleImpulseFactor_1418a2b30, u_Hello_World_1418a2b30: string labels.
_STRING_LABEL = re.compile(r"^([su])_(\w+?)_([0-9a-fA-F]{8,16})$")
# DAT_141a902d0, _DAT_141c5a734, PTR_PTR_1420880c8, PTR_FUN_1418..., PTR_s_x_1418...
_GLOBAL_LABEL = re.compile(
    r"^_*((?:PTR_\w*?|DAT|BYTE|WORD|DWORD|QWORD|UNK|FLOAT|DOUBLE|INT|UINT|BOOL|CHAR|SHORT|USHORT|LONG|ULONG))"
    r"_([0-9a-fA-F]{8,16})$")

DEFAULT_IMAGE_BASE = 0x140000000
DATA_KINDS = ("fields", "strings", "globals")
DEFAULT_MIN_OFFSET = 0x100
_KIND_OF = {"decomp_field": "fields", "decomp_string": "strings", "decomp_global": "globals"}

# The size in bytes of the types that Ghidra writes. A type not in the table has an unknown size.
_TYPE_SIZE: dict[str, int] = {}
for _size, _names in (
    (1, "char uchar byte sbyte undefined undefined1 bool BOOL1 int8_t uint8_t"),
    (2, "short ushort word undefined2 wchar_t wchar16 int16_t uint16_t"),
    (4, "int uint dword undefined4 float long ulong int32_t uint32_t BOOL"),
    (8, "longlong ulonglong qword undefined8 double int64_t uint64_t pointer code_ptr"),
    (16, "undefined16"),
):
    for _n in _names.split():
        _TYPE_SIZE[_n] = _size
_INTEGER_TYPES = frozenset(
    "char uchar byte sbyte undefined undefined1 short ushort word undefined2 int uint dword "
    "undefined4 long ulong longlong ulonglong qword undefined8 int8_t uint8_t int16_t uint16_t "
    "int32_t uint32_t int64_t uint64_t size_t ssize_t intptr_t uintptr_t".split())


def is_ghidra_c(head: bytes) -> bool:
    """True when the first bytes of a ``.c`` file have a Ghidra function marker."""
    return bool(_HEAD_MARKER.search(head))


# ---------------------------------------------------------------- C++ names

def _is_name_char(c: str) -> bool:
    return c.isalnum() or c in "_~`'$"


def _match_back(text: str, close: int) -> int:
    """The index of the ``<`` that matches the ``>`` at ``close``, or -1."""
    depth = 0
    i = close
    while i >= 0:
        c = text[i]
        if c == ">":
            depth += 1
        elif c == "<":
            depth -= 1
            if depth == 0:
                return i
        elif c in "\n;{}":
            return -1
        i -= 1
    return -1


def _match_forward(text: str, open_: int) -> int:
    """The index after the ``>`` that matches the ``<`` at ``open_``, or -1."""
    depth = 0
    i, n = open_, len(text)
    while i < n:
        c = text[i]
        if c == "<":
            depth += 1
        elif c == ">":
            depth -= 1
            if depth == 0:
                return i + 1
        elif c in "\n;{}":
            return -1
        i += 1
    return -1


def sanitize_cpp_names(text: str) -> str:
    """The text with each C++ qualified name changed to an identifier of the same length.

    ``GameType::vftable`` -> ``GameType__vftable``. A template argument list in the name
    (``ParamsMethod<class_X>``) becomes part of the identifier too. The other text stays.
    """
    if "::" not in text:
        return text
    out = list(text)
    n = len(text)
    pos = text.find("::")
    while pos >= 0:
        # Go left over the name parts and the template argument lists.
        j = pos
        while True:
            while j > 0 and _is_name_char(text[j - 1]):
                j -= 1
            if j > 0 and text[j - 1] == ">":
                k = _match_back(text, j - 1)
                if k < 0:
                    break
                j = k
                continue
            if j > 1 and text[j - 2:j] == "::":
                j -= 2
                continue
            break
        # Go right.
        k = pos + 2
        while True:
            while k < n and _is_name_char(text[k]):
                k += 1
            if k < n and text[k] == "<":
                m = _match_forward(text, k)
                if m < 0:
                    break
                k = m
                continue
            if text[k:k + 2] == "::":
                k += 2
                continue
            break
        for i in range(j, k):
            if not (text[i].isalnum() or text[i] == "_"):
                out[i] = "_"
        pos = text.find("::", k)
    return "".join(out)


# ---------------------------------------------------------------- the parser

_PARSER = None


def _parser():
    global _PARSER
    if _PARSER is None:
        import tree_sitter_c as tsc
        from tree_sitter import Language, Parser
        _PARSER = Parser(Language(tsc.language()))
    return _PARSER


def _hex(value: int) -> str:
    return f"-0x{-value:x}" if value < 0 else f"0x{value:x}"


def _int_literal(text: str) -> int | None:
    t = text.rstrip("uUlL")
    try:
        return int(t, 0)
    except ValueError:
        try:
            return int(t, 16) if t.lower().startswith("0x") else int(t, 10)
        except ValueError:
            return None


def _strip_parens(node):
    while node is not None and node.type == "parenthesized_expression" and node.named_child_count == 1:
        node = node.named_children[0]
    return node


class _TypeInfo:
    """A declared or cast type: the base type name and the pointer depth (``int **`` -> 2)."""

    __slots__ = ("base", "depth", "array")

    def __init__(self, base: str, depth: int, array: bool = False):
        self.base, self.depth, self.array = base, depth, array

    def pointee(self) -> "_TypeInfo":
        return _TypeInfo(self.base, max(self.depth - 1, 0))

    def size(self) -> int | None:
        if self.array:
            return None
        if self.depth > 0:
            return 8
        return _TYPE_SIZE.get(self.base)

    def text(self) -> str:
        return self.base + (" " + "*" * self.depth if self.depth else "")


def _declarator_info(decl, base: str) -> tuple[str | None, _TypeInfo]:
    """The name and the type of a (possibly pointer / array) declarator."""
    depth = 0
    array = False
    node = decl
    while node is not None:
        t = node.type
        if t == "pointer_declarator" or t == "abstract_pointer_declarator":
            depth += 1
            node = node.child_by_field_name("declarator")
        elif t in ("array_declarator", "abstract_array_declarator"):
            array = True
            node = node.child_by_field_name("declarator")
        elif t in ("parenthesized_declarator", "abstract_parenthesized_declarator"):
            node = node.named_children[0] if node.named_child_count else None
        elif t == "init_declarator":
            node = node.child_by_field_name("declarator")
        elif t == "function_declarator":
            node = node.child_by_field_name("declarator")
        elif t in ("identifier", "field_identifier"):
            return node.text.decode("latin-1"), _TypeInfo(base, depth, array)
        else:
            break
    return None, _TypeInfo(base, depth, array)


def _type_name(type_node) -> str:
    if type_node is None:
        return ""
    return " ".join(type_node.text.decode("latin-1").split())


def _cast_type(cast) -> _TypeInfo | None:
    desc = cast.child_by_field_name("type")
    if desc is None:
        return None
    base = _type_name(desc.child_by_field_name("type"))
    _, info = _declarator_info(desc.child_by_field_name("declarator"), base)
    return info


def _function_name(fn_def) -> str | None:
    """The name in the declarator of a function definition."""
    node = fn_def.child_by_field_name("declarator")
    while node is not None:
        if node.type == "function_declarator":
            inner = node.child_by_field_name("declarator")
            while inner is not None and inner.type in ("parenthesized_declarator", "pointer_declarator"):
                inner = inner.child_by_field_name("declarator") or (
                    inner.named_children[0] if inner.named_child_count else None)
            if inner is not None and inner.type in ("identifier", "field_identifier"):
                return inner.text.decode("latin-1")
            return None
        node = node.child_by_field_name("declarator")
    return None


def _string_text(node, original: bytes) -> str:
    """The text of a string literal (without the quotes and the prefix), escapes as written."""
    raw = original[node.start_byte:node.end_byte].decode("utf-8", errors="replace")
    q = raw.find('"')
    return raw[q + 1:-1] if q >= 0 and raw.endswith('"') else raw


# ---------------------------------------------------------------- one function

class _Collector:
    """The uses of one function: callees, references, fields, strings and globals."""

    def __init__(self):
        self.calls: dict[str, int] = {}
        self.refs: dict[str, int] = {}
        # (offset, "reads_field" | "writes_field") -> (line, set of casts)
        self.fields: dict[tuple[int, str], tuple[int, set[str]]] = {}
        # text -> (line, address of a label or "")
        self.strings: dict[str, tuple[int, str]] = {}
        self.globals: dict[str, int] = {}

    def field(self, offset: int, relation: str, line: int, cast: str) -> None:
        key = (offset, relation)
        hit = self.fields.get(key)
        if hit is None:
            self.fields[key] = (line, {cast} if cast else set())
        elif cast:
            hit[1].add(cast)


def _access_mode(node) -> tuple[bool, bool] | None:
    """(read, write) for a memory access node, from its place in the expression.

    ``None`` when the code takes the address of the place (``&param_1[2]``): no access.
    """
    child, parent = node, node.parent
    while parent is not None and parent.type == "parenthesized_expression":
        child, parent = parent, parent.parent
    if parent is None:
        return True, False
    if parent.type == "assignment_expression":
        left = parent.child_by_field_name("left")
        if left is not None and left.id == child.id:
            op = parent.child_by_field_name("operator")
            compound = op is not None and op.type != "="
            return compound, True
        return True, False
    if parent.type == "update_expression":
        return True, True
    if parent.type == "pointer_expression":
        op = parent.child_by_field_name("operator")
        if op is not None and op.type == "&":
            return None
    return True, False


def _base_offset(expr, types: dict[str, _TypeInfo]) -> tuple[int, _TypeInfo] | None:
    """For ``base + N`` (or ``base - N``): the byte offset and the type of the base pointer.

    The type of the base is the cast before it (``(longlong)param_1 + 0x884``) or the declared
    type of the variable. ``None`` when the offset is not a constant or the size is unknown.
    """
    expr = _strip_parens(expr)
    if expr is None or expr.type != "binary_expression":
        return None
    op = expr.child_by_field_name("operator")
    if op is None or op.type not in ("+", "-"):
        return None
    left = _strip_parens(expr.child_by_field_name("left"))
    right = _strip_parens(expr.child_by_field_name("right"))
    if left is None or right is None:
        return None
    if right.type != "number_literal" and op.type == "+" and left.type == "number_literal":
        left, right = right, left
    if right.type == "number_literal":
        n = _int_literal(right.text.decode("latin-1"))
    elif right.type == "unary_expression" and right.child_by_field_name("operator").type == "-":
        arg = _strip_parens(right.child_by_field_name("argument"))
        n = _int_literal(arg.text.decode("latin-1")) if arg is not None and arg.type == "number_literal" else None
        n = -n if n is not None else None
    else:
        return None
    if n is None:
        return None
    if op.type == "-":
        n = -n
    base_type = _expr_type(left, types)
    if base_type is None:
        return None
    if base_type.depth == 0:
        if base_type.base not in _INTEGER_TYPES:
            return None
        return n, base_type
    size = base_type.pointee().size()
    if size is None:
        return None
    return n * size, base_type


def _expr_type(expr, types: dict[str, _TypeInfo]) -> _TypeInfo | None:
    expr = _strip_parens(expr)
    if expr is None:
        return None
    if expr.type == "cast_expression":
        return _cast_type(expr)
    if expr.type == "identifier":
        return types.get(expr.text.decode("latin-1"))
    return None


def _field_access(node, types: dict[str, _TypeInfo]) -> tuple[int, str] | None:
    """(byte offset, cast type) of a constant-offset memory access node, or ``None``."""
    if node.type == "pointer_expression":
        op = node.child_by_field_name("operator")
        if op is None or op.type != "*":
            return None
        arg = _strip_parens(node.child_by_field_name("argument"))
        if arg is None:
            return None
        if arg.type == "cast_expression":
            cast = _cast_type(arg)
            if cast is None or cast.depth == 0:
                return None
            hit = _base_offset(arg.child_by_field_name("value"), types)
            if hit is None:
                return None
            return hit[0], cast.pointee().text()
        hit = _base_offset(arg, types)
        if hit is None or hit[1].depth == 0:
            return None
        return hit[0], hit[1].pointee().text()
    if node.type == "subscript_expression":
        arg = _strip_parens(node.child_by_field_name("argument"))
        index = _strip_parens(node.child_by_field_name("index"))
        if arg is None or index is None or index.type != "number_literal":
            return None
        base = _expr_type(arg, types)
        if base is None or base.depth == 0 or base.array:
            return None
        size = base.pointee().size()
        n = _int_literal(index.text.decode("latin-1"))
        if size is None or n is None:
            return None
        return n * size, base.pointee().text()
    return None


def _collect_types(fn_def) -> dict[str, _TypeInfo]:
    """The declared types of the parameters and the local variables of a function."""
    types: dict[str, _TypeInfo] = {}
    stack = [fn_def]
    while stack:
        node = stack.pop()
        t = node.type
        if t in ("parameter_declaration", "declaration"):
            base = _type_name(node.child_by_field_name("type"))
            for decl in node.children_by_field_name("declarator"):
                name, info = _declarator_info(decl, base)
                if name and decl.type != "function_declarator":
                    types[name] = info
            continue
        stack.extend(node.named_children)
    return types


def _walk_function(root, original: bytes, line0: int, self_name: str | None) -> _Collector:
    col = _Collector()
    fn_defs = [c for c in root.named_children if c.type == "function_definition"]
    types = _collect_types(fn_defs[0]) if fn_defs else {}
    stack = [root]
    while stack:
        node = stack.pop()
        t = node.type
        line = line0 + node.start_point[0]
        if t == "call_expression":
            # ``(longlong)(x)`` parses as a call of ``(longlong)``: a cast of a Ghidra type
            # name that the C grammar does not know. Only a bare name is a callee.
            fn = node.child_by_field_name("function")
            if fn is not None and fn.type == "identifier":
                name = fn.text.decode("latin-1")
                col.calls.setdefault(name, line)
                args = node.child_by_field_name("arguments")
                if args is not None:
                    stack.append(args)
                continue
        elif t == "identifier":
            name = node.text.decode("latin-1")
            parent = node.parent
            if parent is not None and parent.type in ("function_declarator",):
                continue
            if _FUNC_LABEL.match(name):
                if name != self_name:
                    col.refs.setdefault(name, line)
            elif m := _STRING_LABEL.match(name):
                col.strings.setdefault(m.group(2), (line, "0x" + m.group(3).lower()))
            elif _GLOBAL_LABEL.match(name):
                col.globals.setdefault(name.lstrip("_"), line)
            continue
        elif t == "string_literal":
            col.strings.setdefault(_string_text(node, original), (line, ""))
            continue
        elif t == "concatenated_string":
            parts = [_string_text(c, original) for c in node.named_children if c.type == "string_literal"]
            col.strings.setdefault("".join(parts), (line, ""))
            continue
        elif t in ("pointer_expression", "subscript_expression"):
            hit = _field_access(node, types)
            if hit is not None:
                mode = _access_mode(node)
                if mode is not None:
                    offset, cast = hit
                    if offset != 0:
                        if mode[0]:
                            col.field(offset, "reads_field", line, cast)
                        if mode[1]:
                            col.field(offset, "writes_field", line, cast)
        stack.extend(reversed(node.children))
    return col


# ---------------------------------------------------------------- ids and nodes

def function_id(name: str) -> str:
    return _make_id(name)


def string_id(text: str) -> str:
    if re.fullmatch(r"[A-Za-z0-9_]+", text):
        return _make_id("str", text)
    digest = hashlib.sha1(text.encode("utf-8")).hexdigest()[:8]
    return _make_id("str", text[:40], digest)


def _string_label(text: str) -> str:
    short = text if len(text) <= 80 else text[:77] + "..."
    return f"str:{short}"


def extract_decomp(path: Path) -> dict:
    """The nodes and edges of a Ghidra pseudo-C file (see the module docstring)."""
    try:
        data = path.read_bytes()
    except OSError as exc:
        return {"nodes": [], "edges": [], "error": f"cannot read {path}: {exc}"}
    source_file = str(path)
    file_id = _make_id(_file_stem(path))
    nodes: list[dict] = [{"id": file_id, "label": path.name, "file_type": "code",
                          "source_file": source_file, "source_location": "L1"}]
    edges: list[dict] = []
    data_nodes: dict[str, dict] = {}
    parser = _parser()
    markers = list(MARKER.finditer(data))
    image_base = DEFAULT_IMAGE_BASE
    for m in markers:
        name = m.group(1).decode("latin-1")
        if _FUNC_LABEL.match(name):
            image_base = int(name.rsplit("_", 1)[1], 16) - int(m.group(2), 16)
            break
    errors = 0
    seen_ids: set[str] = set()

    def edge(src: str, tgt: str, relation: str, line: int, **extra) -> None:
        e = {"source": src, "target": tgt, "relation": relation, "confidence": "EXTRACTED",
             "source_file": source_file, "source_location": f"L{line}", "weight": 1.0}
        e.update(extra)
        edges.append(e)

    def data_node(nid: str, label: str, kind: str, **attrs) -> None:
        if nid not in data_nodes:
            data_nodes[nid] = {"id": nid, "label": label, "file_type": "code", "source_file": "",
                               "source_location": "", "kind": kind, **attrs}

    for i, m in enumerate(markers):
        marker_name = m.group(1).decode("latin-1")
        rva = int(m.group(2), 16)
        start = m.end()
        end = markers[i + 1].start() if i + 1 < len(markers) else len(data)
        chunk = data[start:end]
        line0 = data.count(b"\n", 0, start) + 1
        text = chunk.decode("latin-1")
        clean = sanitize_cpp_names(text).encode("latin-1")
        tree = parser.parse(clean)
        root = tree.root_node
        if root.has_error:
            errors += 1
        fn_defs = [c for c in root.named_children if c.type == "function_definition"]
        name = _function_name(fn_defs[0]) if fn_defs else None
        if fn_defs and name:
            node0 = fn_defs[0]
            label_name = None
            # The label keeps the C++ name of the source (the same bytes).
            for c in _iter_named(node0.child_by_field_name("declarator")):
                if c.type in ("identifier", "field_identifier") and c.text.decode("latin-1") == name:
                    label_name = chunk[c.start_byte:c.end_byte].decode("utf-8", errors="replace")
                    break
            label_name = label_name or marker_name
            fn_line = line0 + node0.start_point[0]
        else:
            name = marker_name
            label_name = marker_name
            fn_line = line0
        fid = function_id(name)
        if fid in seen_ids:
            # Two functions with one name in one file: keep them apart by the address.
            fid = _make_id(name, _hex(rva))
        seen_ids.add(fid)
        nodes.append({
            "id": fid, "label": f"{label_name}()", "file_type": "code", "source_file": source_file,
            "source_location": f"L{fn_line}", "_callable": True, "kind": "decomp_function",
            "name": label_name, "rva": _hex(rva), "address": _hex(image_base + rva),
        })
        edge(file_id, fid, "contains", fn_line)
        col = _walk_function(root, chunk, line0, name)
        for callee, line in col.calls.items():
            if callee != name:
                edge(fid, function_id(callee), "calls", line, context="call")
        for ref, line in col.refs.items():
            if ref not in col.calls:
                edge(fid, function_id(ref), "references", line, context="pointer")
        # One edge for a function and an offset: the graph keeps one edge for a pair of
        # nodes, so a read edge and a write edge would merge. A write wins the relation,
        # and ``access`` tells "read", "write" or "read,write".
        by_offset: dict[int, dict[str, tuple[int, set[str]]]] = {}
        for (offset, relation), hit in col.fields.items():
            by_offset.setdefault(offset, {})[relation] = hit
        for offset, rels in sorted(by_offset.items()):
            nid = _make_id("offset", _hex(offset))
            data_node(nid, f"offset:{_hex(offset)}", "decomp_field", offset=_hex(offset))
            relation = "writes_field" if "writes_field" in rels else "reads_field"
            access = ",".join(a for a, r in (("read", "reads_field"), ("write", "writes_field")) if r in rels)
            casts = set().union(*(c for _l, c in rels.values()))
            line = min(ln for ln, _c in rels.values())
            # ``context`` too: ``graphify callers`` prints it ([read,write]).
            extra = {"access": access, "context": access}
            if casts:
                extra["cast"] = ",".join(sorted(casts))
            edge(fid, nid, relation, line, **extra)
        for text_, (line, address) in col.strings.items():
            nid = string_id(text_)
            attrs = {"text": text_}
            if address:
                attrs["address"] = address
            data_node(nid, _string_label(text_), "decomp_string", **attrs)
            edge(fid, nid, "uses_string", line)
        for gname, line in col.globals.items():
            nid = _make_id(gname)
            addr = int(gname.rsplit("_", 1)[1], 16)
            data_node(nid, gname, "decomp_global", address=_hex(addr), rva=_hex(addr - image_base))
            edge(fid, nid, "uses_global", line)

    nodes.extend(data_nodes.values())
    result = {"nodes": nodes, "edges": edges}
    if errors:
        _LOG.debug("%s: %d of %d functions have syntax errors", path, errors, len(markers))
    return result


def _iter_named(node):
    stack = [node] if node is not None else []
    while stack:
        n = stack.pop()
        yield n
        stack.extend(reversed(n.named_children))


# ---------------------------------------------------------------- the project pass

def read_options(root: Path | None) -> tuple[frozenset[str], str, int]:
    """(data node kinds to keep, id mode, smallest field offset) from ``<root>/.graphifyrc``."""
    kinds: frozenset[str] = frozenset()
    ids = "name"
    min_offset = DEFAULT_MIN_OFFSET
    if root is None:
        return kinds, ids, min_offset
    try:
        from graphify.rcfile import load_graphifyrc
        cfg = load_graphifyrc(Path(root))
    except (OSError, ValueError):
        return kinds, ids, min_offset
    kinds = frozenset(cfg.get("decomp_nodes", ()))
    ids = cfg.get("decomp_ids", ids)
    min_offset = cfg.get("decomp_min_offset", min_offset)
    return kinds, ids, min_offset


def decomp_project_pass(root: Path | None, nodes: list[dict], edges: list[dict]) -> None:
    """Apply the ``decomp_*`` options of ``.graphifyrc`` to the extraction (in place)."""
    if not any(n.get("kind") == "decomp_function" for n in nodes):
        return
    kinds, id_mode, min_offset = read_options(root)
    drop = {n["id"] for n in nodes if _KIND_OF.get(n.get("kind", "")) not in (None, *kinds)}
    if "fields" in kinds and min_offset > 0:
        # A small offset (0x8, 0x10) is in nearly every struct: its node gets thousands of
        # edges and becomes a false hub for the clustering. The size is the absolute value.
        drop |= {n["id"] for n in nodes if n.get("kind") == "decomp_field"
                 and abs(int(str(n.get("offset", "0")), 16)) < min_offset}
    if drop:
        nodes[:] = [n for n in nodes if n["id"] not in drop]
        edges[:] = [e for e in edges if e.get("target") not in drop and e.get("source") not in drop]
    if id_mode != "file":
        return
    remap: dict[str, str] = {}
    for n in nodes:
        if n.get("kind") == "decomp_function" and n.get("source_file"):
            new = _make_id(_file_stem(Path(n["source_file"])), n["id"])
            remap[n["id"]] = new
            n["id"] = new
    for e in edges:
        for key in ("source", "target"):
            new = remap.get(e.get(key))
            if new:
                e[key] = new


def wants_directed(nodes) -> bool:
    """True when the extraction has decompiled functions: callers and callees need directions."""
    return any(n.get("kind") == "decomp_function" for n in nodes)
