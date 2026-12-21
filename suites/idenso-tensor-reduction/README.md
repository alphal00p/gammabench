# Idenso tensor reduction of GammaLoop numerators

Benchmark `idenso-tensor-reduction` (family `tensor-contraction`) measures
GammaLoop's `crates/idenso` on frozen GammaLoop workflow numerators. Each case
admits a saved expression as a typed `SymbolicTensor<PartialStructure>` and
applies one public Idenso operation:

| Case | Fixture | Idenso call | Timed iterations |
| --- | --- | --- | --- |
| `gl16-gamma` | GL16 `aa -> aa` 2L numerator (64 terms) | `simplify_algebra` with default Dirac settings | 1 |
| `gl16-contract` | GL16 numerator | `contract(ContractSettings::default())` | 5 |
| `gl16-canonize` | GL16 numerator | `canonize()` | 5 |
| `gl16-odd-trace-gamma` | GL16 odd-trace summand | `simplify_algebra` with default Dirac settings | 50 |
| `d11-chain-gamma` | contracted D11 temporal chain | `simplify_algebra` with default Dirac settings | 200 |
| `fk0032-color` | projected FK0032 numerator | `simplify_algebra` with default colour settings | 30 |
| `fk0032-contract` | projected FK0032 numerator | `contract(ContractSettings::default())` | 20 |
| `ladder-contract` | massive fermion ladder | `contract(ContractSettings::default())` | 1 |
| `ladder-canonize` | massive fermion ladder | `canonize()` | 20 |

The fixtures and their provenance are listed in
[fixtures/ATTRIBUTION.md](fixtures/ATTRIBUTION.md). Default Dirac
simplification of the factored massive fermion ladder is not a case: a trial
run exceeded three minutes and 17 GB of memory without finishing.

## Clocks and correctness

`compute_ns` is the mean, over the case's consecutive timed iterations in one
process, of `SymbolicTensor::infer` on a fresh copy of the parsed atom plus the
case's Idenso operation. `admit_ns` and `reduce_ns` report those two parts of
the same interval separately. Fixture reading and its SHA-256 check, symbol
registration, parsing, the per-iteration atom clone, one untimed reference
reduction, validation, destruction and printing are outside every clock. See
the contract's `included`/`excluded` lists in [suite.json](suite.json).

Outside the clock, the untimed reference output is canonized with Idenso's
`canonize`. `RESULT` reports the SHA-256 of its Symbolica canonical string
(independent of symbol registration order) with its ordered logical slots and
term counts; the suite requires the recorded values. Each slot is recorded as
the Symbolica canonical string of its atom `rep(dim, index)` (dual
representations wrapped in `dind`), so representation, dimension, orientation
and every index namespace are part of the witness. Every timed output must be
identical to the reference output (expression and typed ordered slots); an output
that is not is canonized and must equal the reference canonical form exactly
(`canonical_fallbacks` counts those). GammaLoop `main`
(`b214f5683ab3`) and PR #457 (`9a2027315b32`) produce identical witnesses for
every case, so their timings form correctness-qualified pairs. A revision that
changes any canonical result fails validation rather than producing a ratio.

The driver uses only public Idenso APIs shared by `main` and PR #457:
`SymbolicTensor::infer`, `contract`, `simplify_algebra`, `canonize`,
`representations::initialize`, `SPENSO_TAG.rank_one_tensor_symbol` and
`SPENSO_TAG.index`. It rejects unknown cases, a fixture with the wrong SHA-256
and invalid iteration counts before any clock; Nix assembly checks this on the
built executable.

## Build and run

The flake input `gammaloop-idenso` pins the measured GammaLoop source. It is
separate from the `gammaloop` input of the generation benchmarks, which stays
unchanged. The driver's [Cargo.toml](driver/Cargo.toml) names Idenso and Spenso
by path inside that source; the recipe substitutes the store path and builds
`--locked --offline` against the committed lock
[nix/locks/idenso-tensor-reduction.lock](../../nix/locks/idenso-tensor-reduction.lock),
a subset of GammaLoop's own `Cargo.lock` (Symbolica `community` at `ea07d9ab`).

Symbolica's licence is read from the runtime environment only. Never put it in
flake inputs, recipes or suite files.

```sh
export SYMBOLICA_LICENSE="$(cat ~/.config/symbolica/license)"
nix build .#idenso-tensor-reduction
nix run .#idenso-tensor-reduction -- results/idenso-run --repeats 15 --warmups 1
nix run .#gammabench -- verify results/idenso-run
```

Select cases with `--task`, for example `--task gl16-gamma --task fk0032-color`.

## Compare GammaLoop revisions

Override only `gammaloop-idenso` with a full commit. The same driver and lock
build every revision whose Idenso public API and dependency set match; a
revision with new dependency versions needs a deliberate lock update.

```sh
nix build .#idenso-tensor-reduction --out-link result-main
nix build .#idenso-tensor-reduction --no-write-lock-file \
  --override-input gammaloop-idenso github:alphal00p/gammaloop/9a2027315b328ecc8786743c2f0468acc4affcd9 \
  --out-link result-pr457
nix run .#gammabench -- variants .gammabench/idenso-main-vs-pr457 \
  --variant main=result-main --variant pr457=result-pr457
nix run .#gammabench -- run .gammabench/idenso-main-vs-pr457/suite.json \
  results/idenso-main-vs-pr457 --repeats 15 --warmups 1
nix run .#gammabench -- report results/idenso-main-vs-pr457 --baseline main \
  --output results/idenso-main-vs-pr457-report
```

Receipts need a full Git commit for the measured source. A local `path:`
checkout carries none and is rejected at evaluation; use `github:` or
`git+file:...?rev=FULL_COMMIT` of a committed revision instead.
