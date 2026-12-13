"""Decompiled code: the extractor for Ghidra pseudo-C (graphify/extractors/decomp.py)."""
from __future__ import annotations

import shutil
from pathlib import Path

import networkx as nx
import pytest

from graphify.extract import _get_extractor, collect_files, extract, extract_c
from graphify.extractors.decomp import extract_decomp, is_ghidra_c, sanitize_cpp_names
from graphify.rcfile import load_graphifyrc

FIXTURE = Path(__file__).parent / "fixtures" / "ghidra"


def _extract(root: Path, cache: Path) -> dict:
    return extract(collect_files(root), cache_root=cache, root=root)


def _corpus(tmp_path: Path, rc: str | None) -> Path:
    root = tmp_path / "corpus"
    shutil.copytree(FIXTURE, root)
    if rc is not None:
        (root / ".graphifyrc").write_text(rc, encoding="utf-8")
    return root


@pytest.fixture(scope="module")
def graph(tmp_path_factory) -> dict:
    """The fixture with all data nodes and all field offsets."""
    root = _corpus(tmp_path_factory.mktemp("all"), "decomp_nodes=all\ndecomp_min_offset=0\n")
    return _extract(root, tmp_path_factory.mktemp("cache"))


def _edges(result: dict, relation: str) -> set[tuple[str, str]]:
    return {(e["source"], e["target"]) for e in result["edges"] if e["relation"] == relation}


def _node(result: dict, nid: str) -> dict:
    return next(n for n in result["nodes"] if n["id"] == nid)


def test_a_ghidra_file_goes_to_the_decomp_extractor(tmp_path):
    assert is_ghidra_c(b"\n// ######## FUN_140271120 rva 0x271120\n")
    assert not is_ghidra_c(b"// plain C\nint main(void) { return 0; }\n")
    plain = tmp_path / "plain.c"
    plain.write_text("int f(void) { return g(); }\n", encoding="utf-8")
    assert all(n.get("kind") != "decomp_function" for n in extract_c(plain)["nodes"])
    ghidra = FIXTURE / "fn_00270000.c"
    assert any(n.get("kind") == "decomp_function" for n in extract_c(ghidra)["nodes"])
    assert _get_extractor(ghidra) is extract_c


def test_sanitize_keeps_the_length():
    text = "*p = enf::CThread::ParamsMethod<class_X>::vftable;\nx = GameType::vftable;"
    clean = sanitize_cpp_names(text)
    assert len(clean) == len(text)
    assert "enf__CThread__ParamsMethod_class_X___vftable" in clean
    assert "GameType__vftable" in clean
    assert sanitize_cpp_names("a = b;") == "a = b;"


def test_functions_have_rva_address_and_bare_ids(graph):
    fn = _node(graph, "fun_140271120")
    assert fn["label"] == "FUN_140271120()"
    assert fn["rva"] == "0x271120"
    assert fn["address"] == "0x140271120"
    assert fn["kind"] == "decomp_function"
    assert fn["source_file"].endswith("fn_00270000.c")
    # A C++ name: the id comes from the full name, the label keeps the ``::``.
    what = _node(graph, "std_future_error_what")
    assert what["label"] == "std::future_error::what()"
    assert what["rva"] == "0x38dbe0"


def test_calls_across_files(graph):
    calls = _edges(graph, "calls")
    assert ("fun_140271120", "fun_140380010") in calls        # in another file
    assert ("fun_140271120", "fun_140271290") in calls
    assert ("fun_140271290", "fun_140271120") in calls
    # ``(longlong)(param_2 - 4)`` is a cast, not a call of ``longlong``.
    assert not any(t == "longlong" for _s, t in calls)
    # A function used as a value.
    assert ("fun_140271120", "fun_14014c0a4") in _edges(graph, "references")


def test_field_offsets(graph):
    access = {(e["source"], e["target"]): (e["relation"], e["access"], e.get("cast"))
              for e in graph["edges"] if e["relation"] in ("reads_field", "writes_field")}
    f = "fun_140271120"
    # One edge for a pair: a read and a write of one offset give writes_field, access read,write.
    assert access[(f, "offset_0x35c")] == ("writes_field", "read,write", "float")
    assert access[("fun_140380010", "offset_0x35c")] == ("writes_field", "write", "float")
    # *(undefined8 *)(param_2 + 8) is a read, param_1[1] (undefined8 *) is a write.
    assert access[(f, "offset_0x8")] == ("writes_field", "read,write", "undefined8")
    assert access[(f, "offset_0x884")] == ("writes_field", "write", "undefined")   # (longlong)param_1 + 0x884
    assert access[(f, "offset_0x10")][:2] == ("writes_field", "read,write")          # += on param_1 + 2
    assert access[("fun_140271290", "offset_0x80")] == ("reads_field", "read", "int")  # param_1 + 0x10, 8-byte items
    # A local array is not a struct field, and offset 0 gives no edge.
    assert (f, "offset_0x20") not in access
    assert (f, "offset_0x0") not in access
    node = _node(graph, "offset_0x35c")
    assert node["label"] == "offset:0x35c" and node["kind"] == "decomp_field"


def test_strings_and_globals(graph):
    strings = _edges(graph, "uses_string")
    assert ("fun_140271120", "str_muzzleimpulsefactor") in strings
    assert ("fun_140271120", "str_initspeed") in strings      # the label s_initSpeed_1418a2b30
    assert _node(graph, "str_initspeed")["address"] == "0x1418a2b30"
    assert any(t.startswith("str_error_can_t_resize") for _s, t in strings)
    globals_ = _edges(graph, "uses_global")
    assert ("fun_140271120", "dat_141c5a734") in globals_     # _DAT_141c5a734
    assert ("fun_140271120", "dat_141a902d0") in globals_
    assert ("fun_140271120", "ptr_ptr_1420880c8") in globals_
    dat = _node(graph, "dat_141c5a734")
    assert dat["address"] == "0x141c5a734" and dat["rva"] == "0x1c5a734"


def test_data_nodes_are_opt_in(tmp_path):
    result = _extract(_corpus(tmp_path, None), tmp_path / "cache")
    kinds = {n.get("kind") for n in result["nodes"]}
    assert "decomp_function" in kinds
    assert not kinds & {"decomp_field", "decomp_string", "decomp_global"}
    assert ("fun_140271120", "fun_140380010") in _edges(result, "calls")
    assert _node(result, "fun_140271120")["rva"] == "0x271120"


def test_small_offsets_have_no_node_by_default(tmp_path):
    result = _extract(_corpus(tmp_path, "decomp_nodes=fields\n"), tmp_path / "cache")
    fields = {n["id"] for n in result["nodes"] if n.get("kind") == "decomp_field"}
    assert fields == {"offset_0x35c", "offset_0x884"}     # 0x8, 0x10, 0x80 are under 0x100
    assert ("fun_140271120", "offset_0x35c") in _edges(result, "writes_field")


def test_options_select_the_data_nodes(tmp_path):
    result = _extract(_corpus(tmp_path, "decomp_nodes=strings\n"), tmp_path / "cache")
    kinds = {n.get("kind") for n in result["nodes"]}
    assert "decomp_string" in kinds
    assert not kinds & {"decomp_field", "decomp_global"}
    assert not _edges(result, "reads_field") and not _edges(result, "uses_global")
    assert _edges(result, "calls")


def test_file_ids_option(tmp_path):
    result = _extract(_corpus(tmp_path, "decomp_ids=file\ndecomp_nodes=none\n"), tmp_path / "cache")
    ids = {n["id"] for n in result["nodes"]}
    assert "fn_00270000_fun_140271120" in ids
    assert "fun_140271120" not in ids
    assert ("fn_00270000_fun_140271120", "fn_00380000_fun_140380010") in _edges(result, "calls")


def test_rc_values():
    with pytest.raises(ValueError):
        _rc("decomp_nodes=fields,bogus\n")
    with pytest.raises(ValueError):
        _rc("decomp_ids=path\n")
    with pytest.raises(ValueError):
        _rc("decomp_min_offset=big\n")
    assert _rc("decomp_min_offset=0x40\n")["decomp_min_offset"] == 0x40
    assert _rc("decomp_min_offset=0\n")["decomp_min_offset"] == 0
    assert _rc("decomp_nodes=none\n")["decomp_nodes"] == []
    assert _rc("decomp_nodes=all\ndecomp_ids=FILE\n") == {
        "decomp_nodes": ["fields", "strings", "globals"], "decomp_ids": "file"}


def _rc(text: str) -> dict:
    import tempfile
    with tempfile.TemporaryDirectory() as d:
        (Path(d) / ".graphifyrc").write_text(text, encoding="utf-8")
        return load_graphifyrc(Path(d))


def test_find_a_node_by_rva(graph):
    from graphify.build import build
    from graphify.serve import _find_node
    G = build([graph], directed=True, root=FIXTURE.resolve())
    assert isinstance(G, nx.DiGraph)
    assert _find_node(G, "0x271120") == ["fun_140271120"]
    assert _find_node(G, "rva 0x271120") == ["fun_140271120"]
    assert _find_node(G, "0x140271120") == ["fun_140271120"]
    assert _find_node(G, "0x1c5a734") == ["dat_141c5a734"]
    assert _find_node(G, "offset:0x35c")[0] == "offset_0x35c"


def test_a_broken_function_does_not_stop_the_file(tmp_path):
    src = (FIXTURE / "fn_00270000.c").read_text(encoding="utf-8")
    broken = src.replace("  float fVar1;", "  float fVar1 = ((( ;", 1)
    path = tmp_path / "fn_broken.c"
    path.write_text(broken, encoding="utf-8")
    ids = {n["id"] for n in extract_decomp(path)["nodes"]}
    assert {"fun_140271120", "fun_140271290"} <= ids
