# GammaLoop Cargo profiles: ci-optim vs perf vs release

Registered in the `cli-runtime` family. This benchmark compiles one Symbolica
workload under three of GammaLoop's Cargo profiles and compares the runtime and
size of the resulting executables.

It corresponds to GammaLoop PR #430 (`perf/cli-thp-profile-buffered-state`,
head `73fb474eea7a4b829935daaf84f837a3fb0cfbc6`, base
`ec5210a53ada24297337aa0a6f8da92548bd321a`), commit `fa5043fa32`
"build: add a thin-LTO `perf` profile for timing runs".

## What is measured

The driver crate is shared with [`symbolica-state-io`](../symbolica-state-io/README.md)
(`../symbolica-state-io/driver`, binary `symbolica-profile-workload`). Its
`Cargo.toml` copies GammaLoop's profile tables verbatim, and
`nix/symbolica-pr430-driver.nix` builds it with `cargo --profile NAME`,
`--locked --offline`, from the same source and lock:

| Variant | Cargo profile | Effective settings for the driver crate |
| --- | --- | --- |
| `ci-optim` | `ci-optim` (inherits `dev-optim`, `dev`) | opt-level 2, dependencies 3, no LTO, 16 codegen units, debug assertions and overflow checks on |
| `perf-thin-lto` | `perf` (PR #430, inherits `release`) | opt-level 3, thin LTO, 16 codegen units, `strip = "symbols"`, no debug assertions or overflow checks |
| `release-fat-lto` | `release` | opt-level 3, fat LTO, 16 codegen units, no debug assertions or overflow checks |

None of them carries debug info, so Cargo strips debug info by default where
`strip` is unset. Crane disables incremental compilation, so `codegen-units`
defaults to 16 where it is unset, and Nix's own stripping is disabled. The receipt records these settings under
`comparison_context.profiles` and each executable's size under
`comparison_context.binary_bytes`.

One iteration expands `(1 + x1 + 2 x2 + ... + n xn)^power`, puts a sum of
rational terms `(x_k - x_{k+1} + k) / (x_k + 2 x_{k+1} + k)^2` over a common
denominator with `together()` (multivariate polynomial GCDs), differentiates the
expansion by `x1`, exports the full Symbolica state to memory, and hashes the
canonical (`PrintOptions::file`) output strings and the state bytes.

- `compute_ns`: mean time of one iteration over the case's consecutive
  iterations in one process. Registering 2000 GammaLoop-like symbols happens
  before the clock.
- `binary_bytes`: size of the executable as built.
- Hyperfine 2.0.0 separately measures the complete process as `process_wall_ns`.

## Workloads

- `expand-heavy`: 7 variables, power 11 (31824 terms), 4 rational terms.
- `rational-heavy`: 6 variables, power 9 (5005 terms), 10 rational terms; the
  common-denominator GCDs dominate.

Both run 2 iterations per process.

## Correctness

Every profile must produce the identical output SHA-256, term counts and state
size, which gates every comparison; the expected values are pinned per task.
Every iteration must reproduce the first one. Each executable also reports the
profile it was built with, and whether debug assertions and overflow checks are
active, and these must match the variant.

## Fidelity and limits

- The workload exercises Symbolica, GammaLoop's main dependency, compiled under
  GammaLoop's profiles; it does not build GammaLoop itself. GammaLoop's own
  crates would see the same profile settings, but their code differs.
- The driver enables Symbolica's `integer-gmp` and `float-mpfr` features, as
  GammaLoop's `symbolica-utils` `native` feature does. Other features in
  GammaLoop's build (serde, bincode, native code generation) are left out;
  this workload does not call them.
- Compilation time is not measured. Build the packages first; measurement only
  runs the realized executables.

## Run

```sh
export SYMBOLICA_LICENSE="$(cat ~/.config/symbolica/license)"
nix build .#cargo-perf-profile
nix run .#cargo-perf-profile -- results/cargo-perf-profile-run --repeats 15 --warmups 1
nix run .#gammabench -- verify results/cargo-perf-profile-run
nix run .#gammabench -- report results/cargo-perf-profile-run \
  --output results/cargo-perf-profile-report --baseline ci-optim
```

The first build compiles Symbolica and its bundled GMP/MPFR three times, once
per profile. Select one case with repeatable `--task` options, for example
`--task rational-heavy-perf-thin-lto`.
