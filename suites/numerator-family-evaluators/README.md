# GammaLoop numerator-family evaluator generation

Benchmark `numerator-family-evaluators` (family `integrand-generation`)
measures GammaLoop integrand generation where numerator-family preparation,
sharing and evaluator construction dominate. Each sample is one complete
`gammaloop` generation CLI process over a frozen run card and graph:

| Case | Graph | Card | What the generation exercises |
| --- | --- | --- | --- |
| `gl297-nnlo-thresholds` | GL297, NNLO QCD to `e+ e- > t t~ h` (`sm-default`, 4 forward loops) | `cards/gl297-nnlo-thresholds.toml` | sixteen cut and threshold evaluator stacks with local and integrated UV terms and threshold counterterms, all reusing one large SM numerator |
| `gl1-thermal-tensors` | GL1, thermal two-loop gluon self-energy (`sm-thermal`) | `cards/gl1-thermal-tensors.toml` | `do_algebra = false`: the QCD numerators keep their colour and Lorentz tensors, and evaluator construction decides which of the many shared numerator families to close, factor, split or slice |

These are the two fast-lane cases GammaLoop PR #438
(`perf/generation-expression-source-and-dual-share`) adds to GammaLoop's CI
gate (`nnlo-thresholds` and `thermal-tensors` in
`benchmarks/performance/suite.toml`). The PR caches prepared numerator
families across cut and threshold counterterm stacks, prepares families
combination-first and shares dual components; GL297 is its headline case and
GL1 guards the open-family rewriting path. Inputs and their provenance are in
[fixtures/ATTRIBUTION.md](fixtures/ATTRIBUTION.md); the cards are GammaLoop's
own, with only the graph path changed.

## Clock and correctness

`process_wall_ns` is Hyperfine 2.0.0's wall time of the CLI process
`gammaloop --clean-state -s STATE CARD`, with one Rayon/OpenMP thread and file
logging off (`GL_LOGFILE_FILTER=off`): startup, built-in model import, graph
import, `generate existing` (numerators, counterterm stacks, numerator-family
preparation and every evaluator the card enables, uncompiled) and saving the
state. See the contract's `included`/`excluded` lists in
[suite.json](suite.json).

Qualification runs outside every clock. [validate.py](validate.py) repeats the
generation in its own directory, requires the card's graph with at least one
evaluator, and evaluates the integrand with `inspect` at the case's fixed
x-space points (GammaLoop's corpus points for the same cases) for every
evaluator method the card builds. Each displayed value, the integrand times
the parameterization Jacobian, must be finite, nonzero and agree with
[reference.json](reference.json) within the case tolerance: relative `1e-9`,
plus an absolute `1e-14` for GL1, whose real parts vanish up to round-off
(`~1e-17`) while its imaginary parts are `O(1)`. The references were recorded
with `validate.py --record` at GammaLoop `main` `8cbb1f275d1e`.

The canonical witness in `RESULT` (`validation_equivalence_fields`) is the
case, the SHA-256 of its reference entry, the generated graph names, the
checked evaluator methods, the point count and `qualified`. Every revision
that passes produces the identical witness, so its timings form
correctness-qualified pairs; a revision whose values leave the tolerance fails
validation and gets no ratio. Observed values and `max_relative_deviation` are
retained diagnostics. This is numerical fixed-point qualification of the
generated integrand, not a symbolic identity of the evaluators.

## Build and run

The flake input `gammaloop-evaluators` pins the measured GammaLoop source,
`main` at `8cbb1f275d1ed9011bd37790292e0671e9b6c332`. It is separate from the
`gammaloop` input of the generation suites and the `gammaloop-idenso` input,
which stay unchanged. The recipe
[nix/numerator-family-evaluators.nix](../../nix/numerator-family-evaluators.nix)
builds GammaLoop's own `gammaloop` binary (`gammaloop-api`, default `cli`
feature, GammaLoop's `[profile.release]` with fat LTO) with crane, `--locked
--offline` from that revision's own `Cargo.lock`. The receipt's build profile is
read from the measured revision's own `[profile.release]` (and any
`.cargo/config.toml` override), with Cargo's release defaults for omitted keys. It sets
`NO_SYMBOLICA_OEM_LICENSE=1`, so no licence key is compiled in.

Symbolica's licence is read from the runtime environment only. Never put it in
flake inputs, recipes or suite files.

```sh
export SYMBOLICA_LICENSE="$(cat ~/.config/symbolica/license)"
nix build .#numerator-family-evaluators
nix run .#numerator-family-evaluators -- results/nfe-run --repeats 5 --warmups 1
nix run .#gammabench -- verify results/nfe-run
```

Select cases with `--task`, for example `--task gl297-nnlo-thresholds`.

## Compare GammaLoop revisions

Override only `gammaloop-evaluators` with a full commit. Each revision's
`Cargo.lock` belongs to its source tree and NAR hash, which move with it.
Everything else is fixed harness: the comparison context records the SHA-256
of `suite.json` (timed command, validation command, controls), `validate.py`
(`harness_sha256`), the reference, cards, fixtures and the build profile.
`gammabench variants` rejects packages whose task declarations or packaged
validator differ, and the report suppresses the paired ratio and splits the
commit history of revisions whose retained harness identity differs.

```sh
nix build .#numerator-family-evaluators --out-link result-main
nix build .#numerator-family-evaluators --no-write-lock-file \
  --override-input gammaloop-evaluators github:alphal00p/gammaloop/FULL_PR438_COMMIT \
  --out-link result-pr438
nix run .#gammabench -- variants .gammabench/nfe-main-vs-pr438 \
  --variant main=result-main --variant pr438=result-pr438
nix run .#gammabench -- run .gammabench/nfe-main-vs-pr438/suite.json \
  results/nfe-main-vs-pr438 --repeats 5 --warmups 1 --timeout 900
nix run .#gammabench -- report results/nfe-main-vs-pr438 --baseline main \
  --output results/nfe-main-vs-pr438-report
```

Receipts need a full Git commit for the measured source. A local `path:`
checkout carries none and is rejected at evaluation; use `github:` or
`git+file:...?rev=FULL_COMMIT` of a committed revision instead.

A local, unpublished smoke comparison (shared 384-core host at load ~250,
one warmup and five balanced rounds, `gammabench variants` of GammaLoop `main`
`8cbb1f275d1e` and the PR #438 review head `432150124223`) qualified both
cases and gave these paired `process_wall_ns` speedups of the PR over `main`:

| Case | `main` median | PR #438 median | Paired speedup, median (range) |
| --- | --- | --- | --- |
| `gl297-nnlo-thresholds` | 12.90 s | 4.72 s | 2.66x (1.99x to 3.34x) |
| `gl1-thermal-tensors` | 2.97 s | 3.06 s | 0.97x (0.96x to 1.08x) |

These are not a sealed published snapshot; publish fresh captures instead.
