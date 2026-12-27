# Spenso ParamTensor contraction kernels

Benchmark `spenso-contraction` (family `tensor-contraction`) measures
GammaLoop's `crates/spenso` contracting two large composite `ParamTensor`s of
factorised symbolic components with the public `Contract::contract`:

| Case | Left operand | Right operand | Output | Timed iterations |
| --- | --- | --- | --- | --- |
| `grouped-single-dense` | dense `[6, 2048]` | dense `[2048, 7]` | `[6, 7]` | 1 |
| `grouped-single-sparse` | dense `[6, 2048]` | sparse `[2048, 7]` | `[6, 7]` | 5 |
| `grouped-interleaved-dense` | dense `[4, 4, 1024]` | dense `[4, 1024]` | `[4, 4, 4]` | 2 |
| `grouped-interleaved-sparse` | dense `[4, 4, 1024]` | sparse `[4, 1024]` | `[4, 4, 4]` | 10 |
| `selector-dense` | dense `[32, 32]` signed permutation | dense `[32, 8, 8]` | `[8, 8, 32]` | 10 |
| `selector-sparse` | dense `[32, 32]` signed permutation | sparse `[32, 8, 8]` | `[8, 8, 32]` | 50 |

All slots are Euclidean (`euc`); each case contracts exactly one axis, labelled
`5`. The workloads transcribe the footprint measurements of GammaLoop's
`crates/spenso/src/tensors/parametric/grouped_contract.rs`
(`measure_footprint`, layouts `Concatenated` and `Interleaved`) and
`selector_contract.rs` (`measure_selector_footprint`) on GammaLoop's
`perf/spenso-contraction-improvements` branch, which adds the grouped
single-axis and interleaved kernels and the signed-permutation selector that
`ParamTensor::contract` dispatches to:

- Grouped cases: the component at flat index `i` (in Spenso's canonical slot
  order) is `(x + grouped_single_bench(s, i)) * (y + i)`, with seed `s = 0` on
  the left and `s = 1` on the right. Free slots are concatenated
  (`[6, 2048] x [2048, 7]`, labels `0, 5` and `5, 9`) or interleave
  (`[4, 4, 1024] x [4, 1024]`, labels `0, 9, 5` and `7, 5`).
- Selector cases: the left operand is the dense `[32, 32]` signed permutation
  over the contracted slot (label `5`) and a free slot (label `30`) whose entry
  at contracted coordinate `c` and free coordinate `(5c + 3) mod 32` is `-1`
  when `c mod 3 = 0` and `+1` otherwise; its other entries are stored zeros. The
  right operand `[32, 8, 8]` (labels `5, 7, 9`) has components
  `(x + selector_bench(i)) * (y + i)`.
- Sparse cases keep only the right components with `i mod 4 = 0` in Spenso's
  canonical flat order (`[7, 2048]` for `grouped-single-sparse`, `[4, 1024]` for
  `grouped-interleaved-sparse`, and `[8, 8, 32]` for `selector-sparse`), in
  sparse storage (`DenseTensor::to_sparse`).

Symbols live in the driver's namespace `spenso_contraction`. Spenso's symbolic
parallelism is set to `SymbolicParallelism::Serial`, so the measurement does not
depend on the host's core count or on the licence-dependent `Auto` policy.

On GammaLoop `main` (`276994d84fde`), none of these pairs reaches a specialised
kernel: its one-hot selector handles only rank-one selectors and its grouped
kernel only sparse x sparse single-axis contractions with non-interleaved free
slots, so every case runs the generic `DataTensor` contraction.

## Clocks and correctness

`compute_ns` is the mean, over the case's consecutive timed iterations in one
process, of `left.contract(&right)` on the prepared operands. Operand
construction, symbol registration, one untimed reference contraction before the
timed ones, the witness, validation, destruction of each output and printing
are outside the clock. See the contract's `included`/`excluded` lists in
[suite.json](suite.json).

Every timed output must be identical to the reference output (storage kind,
structure and every component). The reference witness is:

- `output_storage`, `output_slots` (each the namespace-qualified Symbolica
  canonical string of the slot atom `euc(dim, label)`), `output_components` and
  `output_nonzero`;
- `canonical_sha256`: the SHA-256 of `flat<TAB>canonical<LF>` over all
  components in flat-index order, where `canonical` is Symbolica's
  symbol-order-independent canonical string of the fully expanded component,
  and `canonical_terms`, the total number of expanded terms. Expansion makes the
  witness independent of how a revision groups or factorises equal sums.

`input_sha256` (operand storage kinds, slots and component canonical strings)
pins the workload. `form_sha256`, the same digest over the unexpanded output
components, is reported for diagnosis but not required.

## Compare revisions

The driver uses only public Spenso and Symbolica APIs shared by GammaLoop
`main` and the PR branch, and builds `--locked --offline` against
[nix/locks/spenso-contraction.lock](../../nix/locks/spenso-contraction.lock), the
subset of GammaLoop `276994d84fde`'s `Cargo.lock` that the driver needs. Override
only the flake input `gammaloop-spenso`:

```sh
nix build .#spenso-contraction --out-link result-baseline
nix build .#spenso-contraction --no-write-lock-file \
  --override-input gammaloop-spenso github:alphal00p/gammaloop/FULL_COMMIT \
  --out-link result-candidate
```

A revision that changes GammaLoop's resolved dependencies needs a deliberate
lock update. Symbolica licensing (`SYMBOLICA_LICENSE`) is supplied privately at
runtime.
