# Report: graphify on decompiled code (Ghidra pseudo-C)

Date: 2026-12-01. Branch: `v8`. State: not committed. The user reviews the change first.
Wishes and plan: [WISHES_DECOMPILE.md](WISHES_DECOMPILE.md). Reference docs:
[docs/a3/decompiled-code.md](docs/a3/decompiled-code.md).

## Result

All six wishes work. A `.c` file with the Ghidra markers (`// ######## <name> rva 0x...`) now goes
to a new extractor, `graphify/extractors/decomp.py`. The other `.c` files go to the plain C
extractor, as before.

| # | Wish | Result |
|---|---|---|
| 1 | Struct field offsets | `offset:0x35c` nodes, `reads_field` / `writes_field` edges with `cast` and `access`. Opt-in. |
| 2 | String literals | `str:<text>` nodes, `uses_string` edges. The `s_..._<addr>` and `u_...` labels give strings too. Opt-in. |
| 3 | Global data | `DAT_...` nodes (`_DAT_` is the same node, also `UNK_`, `PTR_...`), `uses_global` edges, `address` and `rva`. Opt-in. |
| 4 | RVA | `rva` and `address` on each function. `explain` prints `RVA:`, `query` prints `rva=`. A hex query finds the node. Always on. |
| 5 | Stable ids | The id is the bare name (`fun_140014680`) by default. `decomp_ids=file` gives the old ids. |
| 6 | Clustering cost | Measured, see below. The flag to skip the step: `--no-cluster`. |

## How to use it on the corpus

1. Put a `.graphifyrc` file in `E:\A3Projects\.external\arma3_re\out\full`:

   ```ini
   decomp_nodes=all
   decomp_min_offset=0x100
   ```

2. Build the graph:

   ```powershell
   graphify update E:\A3Projects\.external\arma3_re\out\full
   ```

3. Ask the questions from the folder of the corpus:

   ```powershell
   graphify explain 0x271120
   graphify callers "offset:0x35c" --relation reads_field --relation writes_field --depth 1
   graphify callers "str:muzzleImpulseFactor" --relation uses_string --depth 1
   graphify callers DAT_141a902d0 --relation uses_global --depth 1
   graphify callees FUN_140271120 --depth 2
   ```

`graphify callers` on an offset prints `[read]`, `[write]` or `[read,write]` for each function.
A change of `.graphifyrc` needs no `--force`: the cache keeps the full result of each file.

## Before and after

On the first 2 test files (`fn_00260000.c`, `fn_00270000.c`):

| | Plain C extractor | New extractor |
|---|---|---|
| Functions | 75 (a syntax error at line 1777 stopped the parse) | 247 (all markers) |
| `calls` edges | 164 | 968 |
| Type nodes (`c_longlong`, `c_undefined`) | yes, 479 `references` edges to them | none |
| Time | 4.2 s | 0.9 s |

The causes of the old result: the C grammar does not know the C++ names of Ghidra
(`GameType::vftable`, `ParamsMethod<class_X>::vftable`). One error stopped the rest of the file.
Now each function parses alone, and the C++ names change to identifiers of the same length before
the parse. On 31 751 functions (196 files), 23.8% had a syntax error without the name change
and 3.2% with it.
A function with an error still gives most of its calls.

## Check on 5 real files (plan item 6)

Files: `fn_00010000`, `fn_00270000`, `fn_00500000`, `fn_00780000`, `fn_00a00000` (916 functions).
Copies in a temporary folder, the originals were not changed. The counts are of the extraction,
before the build drops the calls to functions in other files.

| Options | Nodes | Edges |
|---|---|---|
| none | 921 (916 functions, 5 files) | 4 469: 3 424 calls, 129 references, 916 contains |
| `decomp_nodes=all` | 2 773: + 1 156 globals, 554 strings, 142 offsets | 7 517: + 1 902 uses_global, 651 uses_string, 495 field |
| `decomp_nodes=all`, `decomp_min_offset=0` | 3 005: 374 offsets | 9 229: 2 207 field |

## Size and time (wish 6)

Measured on 196 of the 422 files (31 751 functions). The other files did not exist yet.

| Options | Graph | Extract | Build | Clustering | Peak memory |
|---|---|---|---|---|---|
| `decomp_nodes=all`, `decomp_min_offset=0` | 77 024 nodes, 307 789 edges | 22 s | 10 s | 22 s | 790 MB |
| none | 31 947 nodes, 97 453 edges | 23 s | 6 s | 10 s | 540 MB |

The full `graphify update` took 81 s, and 39 s with `--no-cluster`. For the full corpus
(about 64 000 functions) the estimate is 45-60 s and 1.5-2 GB for the clustering with all
offsets. This is an estimate, not a measurement. The clustering is not too slow for this size.

## Decisions

1. **A new module, not a change of the generic code.** `extract_c` checks the first 4 KB for the
   marker and calls `extract_decomp`. The shared code of the C extractor did not change.
2. **The data nodes are opt-in** (`decomp_nodes`), as plan item 2 asks. The RVA, the bare ids and
   the calls need no option, as plan item 4 asks.
3. **Bare ids are the default.** Without them, the calls between files do not connect, and the
   graph of a binary is a set of islands. A plain C project does not get bare ids.
4. **One field edge for a function and an offset.** The graph keeps one edge for a pair of nodes.
   A read edge and a write edge would merge, and one of them would be lost. So a function that
   reads and writes `+0x35c` gets one `writes_field` edge with `access=read,write`.
5. **`decomp_min_offset`, default `0x100`.** This follows the hub note of the plan. On 196 files,
   `offset:0x8` had 14 615 edges and `offset:0x10` had 9 657. With `0x100`, 2 413 of 2 655 offset
   nodes stay, and the field edges go from 116 798 to 31 400.
6. **The offset is in bytes.** `*(int *)(param_1 + 2)` with `undefined8 *param_1` is `0x10`.
   When the size of the pointed type is unknown (a struct of the user), the access gives no edge.
7. **A directed graph.** As for SQF, a graph with decompiled functions is directed, so the callers
   and the callees stay apart.

## Limits

- The `offset:` nodes are global: all structs share them. `offset:0x35c` lists the functions that
  touch `+0x35c` of any pointer, not of one struct.
- Offset 0 (`*param_1`) gives no edge.
- The global `PTR_PTR_1420880c8` (the allocator) has 9 639 edges. It is a hub too, but the globals
  have no filter yet.
- With `decomp_ids=file`, a call to another file connects only when both files are in the same run.
- Two functions with the same name in two files get the file in their ids (the graphify rule for
  id collisions). Their callers then do not find them by the bare name.
- About 3.2% of the functions have a syntax error after the name change (nested templates with
  backquotes, `operator<<`). Such a function can lose some edges.

## Tests

- `tests/test_decomp.py`: 13 tests, sample in `tests/fixtures/ghidra/` (two files, a call between
  them, field reads and writes, a string, a label, globals, a C++ name, a broken function).
- The related test files: 2 346 passed, 1 failed. The failed test,
  `test_hooks.py::test_worktree_guard_survives_exported_cdpath`, fails on a clean HEAD too.
- The full suite did not run (22 min).

## Changed files

| File | Change |
|---|---|
| `graphify/extractors/decomp.py` | new: the extractor, the C++ name change, the project pass |
| `graphify/extract.py` | `extract_c` sends Ghidra files to `extract_decomp`; the pass at the end of `extract()` |
| `graphify/rcfile.py` | the keys `decomp_nodes`, `decomp_min_offset`, `decomp_ids` |
| `graphify/cache.py` | `_AST_CACHE_SCHEMA` 50 -> 51, so the cached C results run again |
| `graphify/extractors/sqf.py` | `wants_directed` is true for `decomp_function` too |
| `graphify/serve.py` | `rva=` in the `NODE` lines, a hex query finds a node by `rva` / `address` |
| `graphify/cli.py` | `explain` prints `RVA:` |
| `tests/test_decomp.py`, `tests/fixtures/ghidra/` | new tests |
| `docs/a3/decompiled-code.md`, `README.md`, `CHANGELOG.md` | docs |

## Open items

1. A filter for the hub globals (for example `PTR_PTR_1420880c8`), like `decomp_min_offset`.
2. A measurement on the full corpus of 422 files when the export is complete.
3. The commit, after the review.
