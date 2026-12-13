# Wishes: graphify on decompiled code (Ghidra pseudo-C)

Source of the wishes: the arma3_x64.exe analysis in `E:\A3Projects\.external\arma3_re`.
Corpus: `out/full/fn_XXXX0000.c`, one file for each 64 KB of RVA, about 64 000 functions in 422 files.
Each function starts with a comment line: `// ######## FUN_140f29740 rva 0xf29740`.

## What works now

- tree-sitter-c parses the Ghidra pseudo-C. Functions become nodes, calls become `calls` edges.
- A test on 6 files gave 595 function nodes and 8 `calls` edges. That count is correct: the other callees are in other files.

## Wishes

1. **Struct field offsets as nodes.** Reverse work asks "which functions read or write `[reg + 0x35c]`".
   Ghidra writes this as `*(float *)(param_1 + 0x35c)`. Make an optional extractor that adds a node
   `offset:0x35c` and an edge `reads_field` / `writes_field` (write = left side of `=`).
   Optional: keep the cast type (`float`, `int`) as an edge attribute.
2. **String literals as nodes.** Config readers pass key names as strings (`"muzzleImpulseFactor"`).
   An edge `uses_string` from the function to a node `str:<text>` lets a query go from a config key to its reader.
   Ghidra also writes some strings as labels `s_muzzleImpulseFactor_141xxxxxx`. Treat those labels as strings too.
3. **Global data as nodes.** `_DAT_141c5a734` and `DAT_141a902d0` are global constants. An edge `uses_global`
   gives "who uses this constant". Keep the address as a node attribute.
4. **RVA as a node attribute.** Read the `// ######## <name> rva 0x...` line before each function and store `rva`
   on the node. Then `graphify query` / `explain` can print the RVA, and a node can be found by RVA.
5. **Stable node ids across files.** The node id now has the file prefix (`fn_00010000_fun_140014680`).
   For decompiled code the function name is unique in the whole binary. An option to use the bare name as id
   makes a lookup by name simpler.
6. **Big corpus without clustering cost.** 64 000 nodes in 422 files. Check the time and memory of
   the clustering step for this size, and document the flag to skip it if it is too slow.

## Plan for the patch (wishes 1-4)

1. Work in `graphify/extract.py`, in the C extractor (`_C_CONFIG`, `extract_c`). Do not change the shared generic code if a C-only post-pass is enough.
2. Add an opt-in flag (for example `--decompiled` or a config key). Without the flag, normal C projects get the same graph as now.
3. With the flag, walk each `function_definition` again and add:
   - `offset:0xNNN` nodes from `*(T *)(expr + 0xNNN)`, edges `reads_field` / `writes_field` (write = left side of `=`), cast type `T` as an edge attribute;
   - `str:<text>` nodes from string literals and from Ghidra labels `s_<text>_<addr>`, edge `uses_string`;
   - global nodes from `DAT_<addr>` / `_DAT_<addr>`, edge `uses_global`, address as an attribute.
4. Read the comment `// ######## <name> rva 0x...` before each function and store `rva` on the function node. This part needs no flag: the comment format is specific.
5. Add tests next to the existing C extractor tests. Use a small pseudo-C sample with one read, one write, one string, one label and one global.
6. Check on 3-5 real files from `E:\A3Projects\.external\arma3_re\out\full` (read only). Report the node and edge counts.
7. Do not commit. The user reviews the change first.

Expected size: a few hundred nodes of type `offset:` per file. Common offsets (`0x8`, `0x10`) get very many edges. Consider a limit or a filter (for example only offsets >= `0x100`) so these nodes do not become false hubs in clustering.

Current workaround (without the patch): find the functions in the graph (calls), then search the pseudo-C text of those functions for the offset or the string.

## Status (2026-12-01)

All six wishes are done. Nothing is committed. The full result (how to use it, the counts, the
decisions, the limits, the open items) is in [WISHES_DECOMPILE_REPORT.md](WISHES_DECOMPILE_REPORT.md).
The extractor is `graphify/extractors/decomp.py`, the docs are `docs/a3/decompiled-code.md`, the
tests are `tests/test_decomp.py`.

1. Done. `reads_field` / `writes_field` to `offset:0x35c`, with `cast` and `access`. The graph keeps
   one edge for a pair, so read + write is one `writes_field` edge with `access=read,write`.
2. Done. `uses_string` to `str:<text>`, from literals and from `s_` / `u_` labels.
3. Done. `uses_global` to `DAT_...` (also `_DAT_`, `UNK_`, `PTR_...`), with `address` and `rva`.
4. Done. `rva` and `address` on each function. `explain` prints them, `query` prints `rva=`,
   and `graphify explain 0x271120` finds the function.
5. Done, and the default: the id is the bare name (`fun_140014680`). `decomp_ids=file` in
   `.graphifyrc` gives the old ids. With bare ids, the calls between files connect.
6. Done. 196 files (31 751 functions), all data nodes, all offsets: clustering 22 s and 790 MB
   peak. The flag: `--no-cluster`.

How the patch follows the plan:

- Plan 1: the code is a new module, `graphify/extractors/decomp.py`. `extract_c` sends a file with
  the Ghidra markers there. The shared generic code did not change.
- Plan 2: the data nodes are opt-in: `decomp_nodes=all` (or `fields,strings,globals`) in
  `.graphifyrc`. A plain C project gets the same graph as before.
- Plan 3: done (see 1-3 above).
- Plan 4: the RVA needs no option.
- Plan 5: the tests are in `tests/test_decomp.py`, the sample in `tests/fixtures/ghidra/`.
- Plan 6: 5 real files (fn_00010000, fn_00270000, fn_00500000, fn_00780000, fn_00a00000),
  916 functions. Counts of the extraction (before the build drops the calls to other files):

  | Options | Nodes | Edges |
  |---|---|---|
  | none | 921 (916 functions) | 4 469: 3 424 calls, 129 references, 916 contains |
  | `decomp_nodes=all` | 2 773: + 1 156 globals, 554 strings, 142 offsets | 7 517: + 1 902 uses_global, 651 uses_string, 495 field |
  | `decomp_nodes=all`, `decomp_min_offset=0` | 3 005: 374 offsets | 9 229: 2 207 field |

- Plan 7: not committed.
- The hub note: `decomp_min_offset` (default `0x100`). On 196 files `offset:0x8` had 14 615 edges.
  With `0x100`, 2 413 of 2 655 offset nodes stay, and the field edges go from 116 798 to 31 400.
  The global `PTR_PTR_1420880c8` (the allocator) has 9 639 edges. It has no filter yet.
