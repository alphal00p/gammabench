# Threshold overlap search

Registered in the `threshold-subtraction` family. This benchmark measures the
threshold overlap-subspace search that GammaLoop runs before building threshold
counterterms: given the existing threshold E-surfaces of a sample, find maximal
groups whose interiors share a strictly interior center, one Clarabel
second-order cone program (SOCP) per candidate group.

It corresponds to GammaLoop PR #439 (`perf/threshold-ct-overlap-subspace`, head
`178448b2565585791e4f72f6e1f2a9e2b871b748`, base
`ec5210a53ada24297337aa0a6f8da92548bd321a`) and its first commit,
"Harden overlap-subspace feasibility checks and optimize Clarabel SOCP assembly".
That PR reports 73 → 13 Clarabel solves and 6.06 → 3.36 ms per search on the
12-surface interleaved-cluster fixture used here.

## What is measured

The driver in `driver/` is a standalone Rust port of the overlap-search kernel
from `crates/gammalooprs/src/subtraction/overlap_subspace.rs` and
`overlap_subspace_certificate.rs` at the PR head. GammaLoop keeps this kernel
crate-private, so no public API can drive it. The port keeps:

- the `construct_problem` SOCP layout: `r <= 0`, one row per E-surface and one
  second-order cone per energy, with the scale-2 retry for unresolved solves;
- Clarabel 0.11.1, the version both GammaLoop revisions lock, with its default
  settings;
- the strict physical center test beyond input roundoff
  (`Esurface::is_inside_beyond_roundoff`, `e_cm = 64`);
- the search order: the all-member attempt, the pair table, isolated thresholds,
  then candidate groups from the largest size down, in lexicographic order.

Three strategies decide the same structure. Each is a task variant on both cases:

| Variant | Strategy |
| --- | --- |
| `fresh-dense` | Controlled baseline: shares deterministic `BTreeSet` subset ordering and the stricter roundoff center test, while converting dense rows with `CscMatrix::from` and solving every request afresh without memoization or pre-SOCP certification. (Note: PR #439's own in-tree reference already uses direct CSC assembly.) |
| `memoized-csc` | PR #439 without pre-SOCP certification: decision memo per ordered member list, raw-answer memo per exact problem data (capacity 8, at most 8192 entries), direct CSC assembly. |
| `certified-memoized-csc` | The complete PR #439 strategy: before each pair solve in the binary64 normal-square domain `[1e-100, 1e100]`, an exact supporting-plane separation certificate decides clearly disjoint pairs without Clarabel. |

`search_ns` is the mean time of one complete search from fresh per-search state
through the retained groups. Each process runs the workload's `searches`
consecutive timed searches. An untimed preliminary search runs first and supplies
the reference structure. Workload parsing, fixture construction, that preliminary
search, validation and printing are outside the clock. Hyperfine 2.0.0 separately
measures the complete process lifetime as `process_wall_ns`.

## Workloads

The cases in `cases/` are the spheroid thresholds of GammaLoop's
`SpheroidThresholds` test fixture: one-loop massless triangle instances, each
placed by its own external momenta, with foci `center ∓ (0.05, 0, 0)` and bound 2.

- `interleaved-clusters-12`: `INTERLEAVED_CLUSTERS` from PR #439's
  `pair_memo_and_certificates_match_the_reference_with_fewer_solves` test.
  Triples {1,3,5} and {0,8,11} share common interiors, pairs {2,4} and {6,10}
  overlap, 7 and 9 are isolated. 20 timed searches per process.
- `interleaved-clusters-24`: two copies, the second translated by (100, 0, 0)
  and numbered 12–23, to show how the pair table scales (276 pairs instead
  of 66). 10 timed searches per process.

## Correctness

Each task's `expected` fields pin the decided groups, the number of Clarabel
solves, reused answers, reused decisions and certified pairs. On the 12-surface
case these are the PR's figures: 73 solves for `fresh-dense`, and 13 solves,
58 certified pairs and 2 reused decisions for `certified-memoized-csc`.

The `overlap_groups` equivalence field holds every group's members, complement
and the bits of its binary64 center. All strategies must produce the same value,
which gates every paired comparison. Inside each process, every timed search must
reproduce the preliminary search bitwise, including its work counts. Each center
must lie strictly inside its members, every threshold must belong to a group, and
no group may contain another.

## Fidelity and limits

- This is a port, not a build of GammaLoop. The Nix receipt maps no GammaLoop
  source revision to the engine, so these captures are not plotted against
  GammaLoop commit history. `comparisonContext.ported_from` records the
  revision the port follows.
- GammaLoop's exact certificate arithmetic uses Symbolica rationals, which keep
  values below 128 bits inline. The port uses `dashu-ratio`, which does the same.
  The exact semantics agree, but certificate cost is comparable only to within
  that substitution. GammaLoop's `ahash` maps are replaced by the standard library
  `HashMap`.
- The rescue certificates that PR #439 applies after two unresolved solves are
  not ported. These workloads never reach them, and an unresolved solve fails
  the run rather than diverging silently.
- PR #439's LU threshold-counterterm runtime changes (commits `c157feac01` and
  `1676da39ce`) need GammaLoop's integrand. They are excluded here and belong in
  a GammaLoop-built benchmark.

## Run

```sh
nix build .#threshold-overlap-search
nix run .#threshold-overlap-search -- snapshots/threshold-overlap-search-run --repeats 15 --warmups 1
nix run .#gammabench -- verify snapshots/threshold-overlap-search-run
nix run .#gammabench -- report snapshots/threshold-overlap-search-run \
  --output docs/results/threshold-overlap-search-run --baseline fresh-dense
```

Select a single strategy with repeatable `--task` options, for example
`--task interleaved-clusters-12-certified-memoized-csc`. Crates come only from
the committed `driver/Cargo.lock`: each one is a checksum-pinned fetch, and the
driver compiles with `--locked --offline`. Changing a dependency requires a
deliberate lock update.
