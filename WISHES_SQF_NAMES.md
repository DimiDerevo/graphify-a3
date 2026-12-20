# Wishes: SQF function names with a TAG and `fn_` files

Date: 2026-12-16. Status: done on 2026-12-20.
Source of the wishes: the graph update of `E:\A3Projects\DD_MapSharing` (graphify 0.9.114, `graphify update .`).
Code: `graphify/extractors/sqf.py`. The line numbers are from commit `48396e3c`.

## What works now

- The graph has 1275 nodes and 5994 edges. Every SQF file of the mod is in it.
- `graphify explain "DD_MapSharing_main_fnc_broadcastWatchedMap"` shows the callers with the line numbers.

## Problem

- The update prints "CfgFunctions function without a file (110)". These function nodes have no source file.
- A path through a function stops at its name: the callers are on the name node, the callees are on the file node.
- 55 nodes have a second form of the name (`DD_MS_...`), next to the `DD_MapSharing_...` nodes.

## Wishes

1. **Files with the name `fn_<name>.sqf`.** `PREP(name)` (line 310-320) looks only for `functions/fnc_<name>.sqf`.
   DD_MapSharing has `functions/fn_<name>.sqf`. Its own `PREP` macro gives this path in `script_macros.hpp`
   (`FNC_FILE_SYS`). Accept both names.
2. **Names from `TAG`.** `FUNC`, `EFUNC` and `PREP` (lines 270-282, 310-320, 386-390) make the name from `PREFIX`.
   This mod has `PREFIX DD_MapSharing` and `TAG DD_MS` in `addons/main/script_mod.hpp`, and its `FUNC` uses the tag:
   `DD_MS_main_fnc_applyMarker`, not `DD_MapSharing_main_fnc_applyMarker`.
   Use `TAG` only if the `FUNC` macro of the mod uses it. A mod without `TAG` must not change.

## Check

1. Add tests for both wishes to `tests/test_sqf.py`.
2. Run `graphify update . --force` in `E:\A3Projects\DD_MapSharing`. The list "function without a file" must be empty.
3. Run `graphify explain "DD_MS_main_fnc_broadcastWatchedMap"`. One node must show the source file, the callers and the callees.
