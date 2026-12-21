# Fixture attribution and provenance

The first five files below are unmodified copies of saved GammaLoop workflow inputs from
the GammaLoop repository, <https://github.com/alphal00p/gammaloop>. GammaLoop
states that there are no usage restrictions for GammaLoop (repository
`LICENSE`); the expressions are retained here only as frozen benchmark inputs.

Copied from GammaLoop `main` at commit
`b214f5683ab3431b9c3a3931fcc99940e3eb9c95` (2026-12-21). The bytes are
identical at its parent `ec5210a53ada24297337aa0a6f8da92548bd321a`, at the
PR #457 head `9a2027315b328ecc8786743c2f0468acc4affcd9`
(`idenso-hygienic-dummy-scopes`) and at `main`
`8cbb1f275d1ed9011bd37790292e0671e9b6c332`, which merged it.

| Fixture | GammaLoop source path | Introduced in | SHA-256 |
| --- | --- | --- | --- |
| `aa_aa_2l_gl16_integrated_uv_start_after_simplify_metrics.sym` | `crates/idenso/tests/fixtures/` | `4fdbf430b29edd24b9e1292c07ab24a151427dc7` | `1466fa00bf69c90b3261e16f58bd62fa78b2ac2c653b9437835d4300e93fd5f3` |
| `aa_aa_2l_gl16_odd_trace_term.sym` | `crates/idenso/tests/fixtures/` | `c99d433aba6902a9e7b93f14905f331628bed3e9` | `d0db81f5a3cd632034fc3bf9c275dbd396ff16998d5f0e0cd863b2dcb180d894` |
| `d11_contracted_temporal_chain.sym` | `crates/idenso/tests/fixtures/` | `c99d433aba6902a9e7b93f14905f331628bed3e9` | `0121848d8da6f27593677afb4c46ec10192637d2d3cb82bad110690dd5d00c60` |
| `fk0032-projected.expr` | `crates/idenso/benches/data/` | `c99d433aba6902a9e7b93f14905f331628bed3e9` | `dabfc5a6acf62654433ec7c5651a710f760ff01706cf782260464dc1f3dd8e00` |
| `massive-fermion-ladder.expr` | `crates/idenso/benches/data/` | `c99d433aba6902a9e7b93f14905f331628bed3e9` | `71b901a8b7a14ab411085c96e1dac850a9033c5d7958594d71fbb466c267ef2f` |

What they are, as described by GammaLoop's `crates/idenso/examples/dummy_collection.rs`:

- `aa_aa_2l_gl16_integrated_uv_start_after_simplify_metrics.sym`: the GL16
  `aa -> aa` two-loop numerator at the start of integrated UV processing, after
  metric simplification; a flat sum of 64 terms with four external Minkowski slots.
- `aa_aa_2l_gl16_odd_trace_term.sym`: one top-level summand of that numerator
  whose nine gamma matrices form a single closed spinor cycle (an odd trace).
- `d11_contracted_temporal_chain.sym`: the literal contracted D11 temporal
  gamma chain of a rejected analytic numerator.
- `fk0032-projected.expr`: the projected FK0032 numerator (factored).
- `massive-fermion-ladder.expr`: the massive fermion ladder numerator (factored).

The driver rewrites the namespaces `gammalooprs::` and
`subclass_preservation_benchmark::` to its local `idenso_tensor_reduction::`
in memory before parsing, as GammaLoop's own example and chain-precheck tests
do. The committed files are never changed, and the driver rejects any fixture
whose SHA-256 differs from the table above.

## Synthetic BMHV fixture

`bmhv-separate-dirac-words.expr` (SHA-256
`e1662498c95e7e682d729cd3c1a10fcfdffd512f5756f83a33691f5acac2d4d7`) is not a
GammaLoop file. It was written for this suite by
[generate_bmhv_separate_words.py](generate_bmhv_separate_words.py) (Python
standard library; `python generate_bmhv_separate_words.py 16` reproduces it
byte for byte) and is released with Gammabench under its MIT licence. It is a
flat sum of 16 fermion-loop x open-line summands of separate explicit-spinor
Dirac matrices in the BMHV spaces of `d` and `dh`, written in the driver's own
namespace `idenso_tensor_reduction::`, which needs no rewrite. Its structure
follows the separate-matrix words of GammaLoop PR #452's
`crates/idenso/src/dirac/bmhv/tests/word_memo.rs`
(`9896075dd506cf5c18564538c6df7126cbf9d0e2`); no code or expression was
copied from it.

## Synthetic BMHV settled-summand fixtures

| Fixture | Generator mode | Top-level terms | SHA-256 |
| --- | --- | --- | --- |
| `bmhv-settled-simplify.expr` | `simplify` | 205 | `87c2650a0d59ba98fe262475c6523fd65ac1c9e8f7905672cb2189594e435fb5` |
| `bmhv-settled-projection.expr` | `projection` | 324 | `9d164fff0bb6e2009d622d5422c3263415f7d07750c4a69f24076ad895998b14` |

These are not GammaLoop files. They were written for this suite by
[generate_bmhv_settled_summands.py](generate_bmhv_settled_summands.py) (Python
standard library; `python generate_bmhv_settled_summands.py simplify` and
`... projection` reproduce them byte for byte) and are released with
Gammabench under its MIT licence. Each is a flat BMHV sum, in the driver's own
namespace `idenso_tensor_reduction::` (no rewrite), of many settled summands
(weighted products of barred and hatted invariants of compact vectors
`p0`..`p5` with the free full metric or two full vectors on `mu` and `nu`) and
a few weighted active products (closed embedding cycles, a Levi-Civita tensor,
embedded subspace vectors and, for `simplify`, the trace `tr[gamma^mu gamma^nu]`).

The generator transcribes the `bmhv-settled-summands` case (`SettledSummands`)
of `benchmarks/performance/idenso_sample.rs` on GammaLoop PR #456
(`perf/idenso-bmhv-settled-summand-cache`, commit
`6fde9611c2cc1b17de761f78443ba7fe072ab3f1`, "ci(performance): add an
extensible idenso gate for settled BMHV summands"). It reproduces those inputs
as text, with GammaLoop's namespace `idenso_sample::` replaced by
`idenso_tensor_reduction::`. Before committing, both fixtures were parsed by
this driver and compared with the atoms that `SettledSummands::simplify_input`
and `projection_input` build in that namespace at GammaLoop `main`
`8cbb1f275d1ed9011bd37790292e0671e9b6c332`: they are equal.
