# Decompiled code (Ghidra pseudo-C)

graphify reads the pseudo-C that Ghidra exports, without an LLM. The code is in
`graphify/extractors/decomp.py`. The tests are in `tests/test_decomp.py`.

## Which files

A `.c` file goes to this extractor when its first 4 KB have a Ghidra marker line:

```c
// ######## FUN_140f29740 rva 0xf29740
```

Each marker starts one function. The extractor parses each function on its own, so a syntax
error stays in that function. Before the parse, it changes the C++ names of Ghidra
(`GameType::vftable`, `enf::CThread::ParamsMethod<class_X>::vftable`) to identifiers of the
same length. The other `.c` files go to the plain C extractor, as before.

## What the graph gets

| Node | Id | Label | Attributes |
|---|---|---|---|
| Function (`decomp_function`) | the bare name: `fun_140014680` | `FUN_140014680()` | `rva`, `address`, `name` |
| Field offset (`decomp_field`) | `offset_0x35c` | `offset:0x35c` | `offset` |
| String (`decomp_string`) | `str_muzzleimpulsefactor` | `str:muzzleImpulseFactor` | `text`, `address` (label only) |
| Global data (`decomp_global`) | `dat_141c5a734` | `DAT_141c5a734` | `address`, `rva` |

| Edge | From | To | Notes |
|---|---|---|---|
| `calls` | function | function | a call by name, also to a function of another file |
| `references` | function | function | context `pointer`: the function as a value (`*(code **)(p + 8) = FUN_x`) |
| `reads_field` / `writes_field` | function | field offset | one edge for a pair: `writes_field` when the function writes the offset. Attributes `access` (`read`, `write`, `read,write`) and `cast` (`float`, `int,undefined4`) |
| `uses_string` | function | string | a literal `"..."` or a label `s_text_1418a2b30` / `u_...` |
| `uses_global` | function | global data | `DAT_`, `_DAT_` (same node), `UNK_`, `PTR_...` |
| `contains` | file | function | |

Rules for the field offsets:

- The offset is in bytes. For `*(int *)(param_1 + 2)` with `undefined8 *param_1`, the offset is
  `2 * 8 = 0x10`. `(longlong)param_1 + 0x884` is `0x884`. `param_1[3]` is `3 * 8 = 0x18`.
- The extractor knows the sizes of the Ghidra types (`undefined1..8`, `byte`, `int`, `float`,
  `longlong`, pointers, ...). When the size of the base type is unknown (a struct of the user),
  the access gives no edge.
- The graph keeps one edge for a pair of nodes. So a function that reads and writes `+0x35c`
  gets one `writes_field` edge with `access=read,write`. The edge has the same text in
  `context`, so `graphify callers` prints `[read]`, `[write]` or `[read,write]` for each function.
- A write is the left side of `=`. `+=`, `|=`, `++` give a read and a write. `&param_1[2]`
  gives no edge. Offset 0 gives no edge (`*param_1`).
- A local array (`undefined8 auStack_28 [4]`) is not a struct.
- The `offset:` nodes are global: all structs share them. `offset:0x35c` lists all functions that
  read or write `+0x35c` of any pointer.

The graph of a corpus with decompiled functions is directed (as with SQF), so `calls`,
`reads_field` and `writes_field` keep their direction.

## Options (`.graphifyrc` in the scan root)

Without options, the graph has the functions, their `calls` and `references`, and the RVA. The
data nodes (field offsets, strings, globals) are opt-in, so a plain C project and a Ghidra corpus
without options get no extra nodes.

```ini
# The data nodes to add: any of fields, strings, globals; or all; or none (default).
decomp_nodes=all
# The smallest field offset with a node (default 0x100). 0 keeps all offsets but 0.
decomp_min_offset=0x100
# The function ids: name (default, fun_140014680) or file (fn_00010000_fun_140014680).
decomp_ids=name
```

Why `decomp_min_offset`: a small offset is in nearly every struct. On 196 files, `offset:0x8`
had 14 615 edges and `offset:0x10` had 9 657. Such a node is a false hub for the clustering and
for `query`. With `0x100`, 2 413 of the 2 655 offset nodes stay, and the field edges go from
116 798 to 31 400. To ask about a small offset, set `decomp_min_offset=0`.

The AST cache keeps the full result of each file. The options apply at the end of the extraction,
so a change of the options does not need `--force`.

With `decomp_ids=file`, a call to a function of another file finds its target only when both
files are in the same run: a full build, or an update that extracts both files. With
`decomp_ids=name` (the default), the calls between files always connect.

Two functions with the same name in one file get the address in the id of the second one.
Two functions with the same name in two files get the file in their ids (the usual graphify
rule for id collisions). The function names of a binary are unique nearly always.

## Queries

```powershell
graphify update E:\A3Projects\.external\arma3_re\out\full
graphify explain 0x271120
graphify explain FUN_140271120
graphify callers "offset:0x35c" --relation reads_field --relation writes_field --depth 1
graphify callers "str:muzzleImpulseFactor" --relation uses_string --depth 1
graphify callers DAT_141a902d0 --relation uses_global --depth 1
graphify callees FUN_140271120 --depth 2
```

- The `offset:`, `str:` and `DAT_` queries need `decomp_nodes` in `.graphifyrc`.
- `explain` prints the line `RVA:` for a function or a global.
- The `NODE` lines of `query` have `rva=0x...`.
- A query that is a hex number (`0x271120`, `rva 0x271120`, `0x140271120`) finds the node with
  that `rva` or `address`. When no node has it, the usual search runs.

## Size and time (wish 6)

Measured on 2026-12-01 on `arma3_re/out/full`, 196 of the 422 files (31 751 functions), 12 workers.
The other files of the corpus did not exist yet.

| Options | Graph | Extract | Build | Clustering | Peak memory |
|---|---|---|---|---|---|
| `decomp_nodes=all`, `decomp_min_offset=0` | 77 024 nodes, 307 789 edges | 22 s | 10 s | 22 s, 1 417 communities | 790 MB |
| no options | 31 947 nodes, 97 453 edges | 23 s | 6 s | 10 s, 264 communities | 540 MB |

The whole `graphify update` (with `graph.html` and `GRAPH_REPORT.md`) took 81 s. With
`--no-cluster` it took 39 s.

The full corpus has about 64 000 functions, twice this sample. The time and the memory of the
clustering step grow about linearly with the number of edges. So expect about 45-60 s and
1.5-2 GB for clustering with all data nodes and all offsets. The default `decomp_min_offset`
removes about 85 000 of the 308 000 edges of the sample, so the real cost is smaller. This is an estimate, not a measurement. The
clustering is not too slow for this size, but `--no-cluster` halves the time of an update.

To skip the clustering step:

```powershell
graphify update E:\A3Projects\.external\arma3_re\out\full --no-cluster
```

`--no-cluster` writes the raw graph to `graph.json` and does not make `GRAPH_REPORT.md`
communities or `graph.html`. `explain`, `query`, `callers` and `callees` work on that graph.
`graphify cluster-only <path>` makes the communities later.
