# UV power counting of GammaLoop graphs

Benchmark `uv-power-counting` (family `uv-renormalization`) measures
GammaLoop's `gammalooprs::uv::UltravioletGraph::compute_dod`, the UV degree of
divergence of a subgraph, on frozen three-loop graph sets. Each case parses a
graph file with a built-in GammaLoop model, enumerates one kind of target
subgraph on every graph and calls `compute_dod` once per target:

| Case | Fixture | Model | Targets | Graphs | `compute_dod` calls |
| --- | --- | --- | --- | --- | --- |
| `rqft-ghg-3l-cycles` | RQFT 3L ghost self-energy | `sm` | all cycle unions | 78 | 979 |
| `rqft-ghg-3l-spinneys` | RQFT 3L ghost self-energy | `sm` | candidate spinneys | 78 | 638 |
| `rqft-a-3l-cycles` | RQFT 3L photon self-energy, no ghosts | `sm`, `MD = 0` | all cycle unions | 27 | 342 |
| `scalar-3l-corpus-cycles` | scalar 3L corpus `GL04`, `GL16`, `GL02` | `scalars` | all cycle unions | 3 | 117 |

Targets are taken on each graph's non-dummy domain (`no_dummy()`), without the
empty subgraph:

- **candidate spinneys**: `UltravioletGraph::spinneys`, every union of cycles
  with `local_dod >= 0`; these are the subgraphs `classified_spinneys`
  power-counts during UV subtraction.
- **all cycle unions**: `UltravioletGraph::all_cycle_unions`, the inventory
  that `uv::profile` power-counts to select divergent UV limits.

The fixtures and their provenance are listed in
[fixtures/ATTRIBUTION.md](fixtures/ATTRIBUTION.md). The models are GammaLoop's
built-in models, embedded in `gammalooprs` at compile time
(`load_generic_model`), so the driver reads no model files at runtime. The
photon case simplifies `sm` with a massless down quark, as GammaLoop's
`finite_part_photon_3loop_no_ghost` test does.

## Clock and correctness

`compute_dod_ns` is the total time of one `compute_dod` call per target, in
sorted order, in one process. Argument and fixture SHA-256 checks, GammaLoop
initialisation, model loading, DOT parsing, target enumeration, labelling and
sorting happen before the clock; witness construction and printing after it.
See the contract's `included`/`excluded` lists in [suite.json](suite.json).

Targets are sorted by (graph index, graph name, subgraph `string_label()`).
Outside the clock the degrees become exact witnesses: the number of graphs and
`compute_dod` calls, the count with `dod >= 0`, the sum, minimum and maximum
degree, and `dods_sha256`, the SHA-256 of the newline-terminated listing
`graph_name<TAB>subgraph_label<TAB>dod` in that order. The suite requires the
recorded values; `dods_sha256` pins every individual degree. GammaLoop `main`
(`ec5210a53ada`) and PR #428 (`f97e64ca027c`) produce identical witnesses for
every case, so their timings form correctness-qualified pairs. A revision that
changes any degree fails validation rather than producing a ratio.

The driver uses only public `gammalooprs` APIs shared by both revisions:
`initialisation::initialise`, `utils::load_generic_model`,
`ModelGammaLoopExt::{default_param_card, simplify}`, `Graph::from_dot`,
`FeynmanGraph::no_dummy` and `UltravioletGraph::{spinneys, all_cycle_unions,
compute_dod}`. It rejects unknown cases and a fixture with the wrong SHA-256
before GammaLoop initialisation; Nix assembly checks this on the built
executable.

## Build and run

The flake input `gammaloop-uv` pins the measured GammaLoop source, GammaLoop
`main` at `ec5210a53ada24297337aa0a6f8da92548bd321a` (the base of PR #428). It
is separate from the `gammaloop` input of the generation benchmarks, which stays
unchanged. The driver's [Cargo.toml](driver/Cargo.toml) names `gammalooprs` and
`linnet` by path inside that source; the recipe substitutes the store path and
builds `--locked --offline` against the committed lock
[nix/locks/uv-power-counting.lock](../../nix/locks/uv-power-counting.lock),
the subset of GammaLoop's own `Cargo.lock` that the driver needs (Symbolica
`community` at `ea07d9ab`).

Symbolica's licence is read from the runtime environment only. Never put it in
flake inputs, recipes or suite files.

```sh
export SYMBOLICA_LICENSE="$(cat ~/.config/symbolica/license)"
nix build .#uv-power-counting
nix run .#uv-power-counting -- results/uv-run --repeats 15 --warmups 1
nix run .#gammabench -- verify results/uv-run
```

Select cases with `--task`, for example `--task scalar-3l-corpus-cycles`.

## Compare GammaLoop revisions

Override only `gammaloop-uv` with a full commit. The same driver and lock build
every revision whose public API and dependency set match; a revision with new
dependency versions needs a deliberate lock update.

```sh
nix build .#uv-power-counting --out-link result-main
nix build .#uv-power-counting --no-write-lock-file \
  --override-input gammaloop-uv github:alphal00p/gammaloop/f97e64ca027c93b614e4a63250a1fe44a965e6aa \
  --out-link result-pr428
nix run .#gammabench -- variants .gammabench/uv-main-vs-pr428 \
  --variant main=result-main --variant pr428=result-pr428
nix run .#gammabench -- run .gammabench/uv-main-vs-pr428/suite.json \
  results/uv-main-vs-pr428 --repeats 15 --warmups 1
nix run .#gammabench -- report results/uv-main-vs-pr428 --baseline main \
  --output results/uv-main-vs-pr428-report
```

Receipts need a full Git commit for the measured source. A local `path:`
checkout carries none and is rejected at evaluation; use `github:` or
`git+file:...?rev=FULL_COMMIT` of a committed revision instead.
