# Generation suite

This suite separates four output contracts. A count, an owned incidence graph,
a signed momentum-routed diagram, and a complete `FeynmanDiagram` are different
outputs and must not share a speed ranking. A separate numerator-grouped contract
(see [Numerator grouping](#numerator-grouping)) measures grouping itself. The aggregate numerator product is
excluded from the public full-object completion clock. Qualification uses the
official serializer after that clock, including all fourteen fields and complete
group/report metadata.

The portable adapters use immutable external tool checkouts. They do not inject
private constructors or copy gammaloop's packages into this repository. Original
private-constructor adapters are explicitly archival in `historical-source`.

Prepare sources using the repository's lock file, overriding local checkouts when
available. A local override must be clean and match the exact declared revision:

```sh
gammabench sources tools.lock.json --tool gammaloop --tool symbolica --tool feyngraph \
  --override gammaloop=/path/to/gammaloop --override symbolica=/path/to/symbolica \
  --override feyngraph=/path/to/FeynGraph > resolved-tools.json
python suites/generation/prepare.py --resolved-tools resolved-tools.json \
  --contract materialized --engines linnet graphica feyngraph \
  --cases qed_photon_2pt_l3 --output .gammabench/generation --build
gammabench run .gammabench/generation/suite.json snapshots/my-generation-run \
  --repeats 15 --warmups 1
```

For `qgraf` or `nauty`, resolve those tool pins as well. QGRAF is supplied from
upstream under its terms, and can also be supplied as `--qgraf-binary`; binaries
are hash-bound in the prepared suite. The nauty archive is compiled with the
public OUTPROC callbacks to materialize actual adjacency and native automorphism
orders. The callback is bounded to at most fourteen vertices and rejects inexact
group orders. No engine implementation is redistributed.

Use `--contract signed-routed --engines linnet qgraf`, or
`--contract full-public --engines linnet`. The full and signed adapters require
Symbolica at runtime; configure any required license privately. Credentials are
not explicit snapshot environment fields. `--contract count` currently builds
the Linnet, Graphica and FeynGraph public count adapters; the original native
QGRAF/nauty suppressed-output controls are retained with the historical sources
and measurements.

`--build` creates an independent Cargo package with dependencies pointing to the
resolved source roots. Its Cargo lock, binary digest, inputs and prepared
manifest are inspectable. Without `--build`, preparation emits the source/build
plan only. Use a new output directory each time. Builds require Rust, C/C++/Fortran
toolchains and GMP/MPFR, as appropriate to the selected adapters.

All cross-engine validation runs outside the completion clock. Incidence output
is certified independently with Linnet and Graphica canonicalizers, including
native automorphism factors. Signed output additionally checks all-edge momentum
conservation and a primitive integer cycle lattice; the canonical physics
certificate contains graph identities and signed rational factors, independent
of the legal loop basis. Validation fingerprints establish comparisons only for
the same immutable workload and output contract.

Twelve primary workloads exercise simple cubic graphs, trees, vacuum multigraphs,
scalar mixtures, many photon attachments, directed QED/QCD, coupling budgets and
a 119-vertex Standard Model. Additional small variants remain available in the
fixtures. Unsupported combinations are listed explicitly in the prepared suite.
FeynGraph's public partition API cannot represent the degree-one tree control;
QGRAF 3.6.10 rejects the zero-external families. See `ATTRIBUTION.md` for fixture
origins and licensing.

Completed historical studies are in `snapshots/historical`. They preserve the
original run/manifest/source identities, matched native rounds, warmups, timeouts,
semantic gates and software-counter envelopes. They are marked
`historical-import`, not fresh reruns. Large graph dumps and raw profiles are
external hash-addressed references; imported counter values are replayed from
those originals before sealing. Whole-process software counters include
observation/drop and are wider than the diagram completion endpoint. Per-process
heap peaks are never added to claim a simultaneous process-tree peak.

## Numerator grouping

`full-public` builds complete diagrams with `NumeratorGrouping::None`. The
separate `numerator-grouped-full-diagrams-v1` contract measures numerator
grouping itself: `BuiltDiagramSet::group` with `Grouping::UpToScalar`
(`fully_numerical_substitution = false`, five samples, seed 3) on a freshly
generated, ungrouped full-numerator cross-section set. Its completion clock
(`grouping_ns`) covers comparison-frame preparation, parameter-point
prescreening, exact sample comparison, collapse and provenance validation.
`generate -> route -> select -> numerators` before it is reported separately as
`generation_ns`. Model setup, observation, drop and qualification stay outside
both clocks.

This contract needs FeynKit's staged `Request` API, which the historical
`tools.lock.json` GammaLoop pin (`d83bfc69`) predates. Its revisions are pinned
in `grouping.tools.lock.json`, one Git source per variant, and that historical
pin is unchanged:

| Variant | Tool | GammaLoop revision |
| --- | --- | --- |
| `base` | `gammaloop-base` | `5b455a141582` (main, parent of PR #435) |
| `candidate` | `gammaloop-candidate` | `d2a7ff93262a` (PR #435, `perf/feynkit-grouping-prescreen`) |

PR #435 adds exact integer parameter-point prescreening (`Pattern::Literal`),
lowered-network reuse with `ExecutionPlan` replay and `Mersenne61` mod-p
contraction, and exact scalar comparison in one shared-field `SampleDomain`
over `MultiquadraticField`. All three run inside the measured `group` stage. The
workloads are the PR's targets: the `inventory_z_nnlo` (ZZ) and
`inventory_gamma_z_nnlo` (gamma*+Z) blocks of the GammaLoop e+ e- -> t t~
campaign card, plus two NLO smoke cases:

| Case | Ungrouped | Exact zeros | In vanishing groups | Groups | Group sizes |
| --- | ---: | ---: | ---: | ---: | --- |
| `epem_z_ttx_nlo` | 9 | 6 | 0 | 3 | 3 x 1 |
| `epem_az_ttx_nlo` | 32 | 23 | 0 | 8 | 7 x 1, 1 x 2 |
| `epem_z_ttx_nnlo` | 175 | 107 | 0 | 68 | 68 x 1 |
| `epem_az_ttx_nnlo` | 631 | 415 | 22 | 174 | 154 x 1, 20 x 2 |

Grouping also removes whole groups that integrate to zero: their master is odd
under a loop relabelling, or their ratio-weighted weight cancels. FeynKit does not
expose these groups or count them as zero numerators. Their member count is
therefore certified separately.

Each request is built as `gammaloop generate xs ... --only-diagrams` builds it:
the shared process grammar (`Request::parse`), particle restriction
`e+ e- t t~ u u~ d d~ s s~ c c~ b b~ g ghG ghG~` with `z` or `a z`, squared
orders `QED^2==4`, forward loops with `QCD=n` unresolved content,
self-energy/tadpole/massless-snail vetoes, one blob per side, no spectators and
left-right symmetrized cuts. The model is FeynKit's embedded `sm` with the u, d,
s, c and b masses made structural zeros (`Model::with_massless_particles`). The
card imports `sm-no_b_mass` through GammaLoop instead. Parameters stay symbolic
during grouping, so their numerical values do not enter the comparison. These
workloads exercise EW couplings (`cw`, `sw`, `MT`, complex couplings), light-quark
and top loops and exact zero detection. Every accepted group in them has a
member/master ratio of exactly `1`: FeynKit's flavour classes already merge
light-quark loop flavours before grouping. Non-unit scalar ratios are supported
by the qualification, but these cases do not exercise them.

```sh
gammabench sources suites/generation/grouping.tools.lock.json \
  --tool gammaloop-base --tool gammaloop-candidate --cache-dir .gammabench/sources \
  --override gammaloop-base=/path/to/clean/5b455a14 \
  --override gammaloop-candidate=/path/to/clean/d2a7ff93 > resolved-grouping.json
python suites/generation/prepare_grouping.py --resolved-tools resolved-grouping.json \
  --output .gammabench/grouping --build
gammabench run .gammabench/grouping/suite.json snapshots/my-grouping-run \
  --repeats 15 --warmups 1
gammabench report snapshots/my-grouping-run --output my-grouping-report --baseline base
```

Without `--override`, `sources` fetches each pinned commit. `--variants` selects
other `LABEL=TOOL` pins from a copy of the lock file (`--tools-lock`), and
`--cases` selects workloads. Each variant gets an independent Cargo package
whose dependencies point into its read-only checkout and which reuses that
checkout's `Cargo.lock` and `[patch]` tables, so each driver links exactly the
Symbolica revision its GammaLoop revision pins. After the build, every package
identity (name, version, source, checksum) in the resolved lock must occur in the
checkout's own lock: only the adapter may be added, and only unused packages may be
dropped. Each build passes its own `--target-dir`, so an exported
`CARGO_TARGET_DIR` does not redirect it. The build receipt records every lock,
metadata and binary digest. Add `--offline` to build from the local Cargo
cache. Tasks run with `BENCH_THREADS=1` and `RAYON_NUM_THREADS=1` (`--threads`
changes both). `Run::threads` alone does not bound the work: PR #435's exact
sample stage also uses Rayon's global pool.

Qualification (`validate_grouping.py`) runs the adapter's `grouped-dump` mode
outside every clock. The dump holds the model fingerprint, a structural inventory
captured before grouping (each ungrouped diagram's name, source index, FeynKit
structural `source_id`, interactions and `(tail, head, particle)` edges) and the
group provenance. It checks:

- inventory names, source indices and `source_id`s are unique. Every member's name,
  source index and `source_id` belong to the same inventory entry, and every
  master leaves grouping with that entry's structure;
- every master appears in its own group exactly once with ratio `1`;
- members are disjoint source diagrams. Members, zero numerators removed by
  grouping and members of removed vanishing groups account for every ungrouped
  diagram, with certified zero and vanishing counts;
- every ratio and overall factor evaluates at the model's parameter point, so
  each ratio is a pure model-parameter scalar. Bookkeeping heads are evaluated by
  FeynKit's public `evaluate_overall_factor`. A factor that reduces to an exact
  rational must evaluate to it;
- each master's overall factor equals the ratio-weighted sum of its members'
  factors;
- the timed RESULT counts and group-size histogram are recomputed from the
  members;
- these match the case's certified model fingerprint, structural inventory digest,
  group count, member count and histogram. Every non-unit ratio, member factor and
  master factor matches its own certified value (relative tolerance 1e-9), so a sign
  flipped in both a master and its members does not cancel out of the check;
- `grouping_sha256` matches. That digest covers the model fingerprint, the
  structural inventory, the exact master/member partition, every canonical ratio
  and overall-factor string, every exact reduced factor and every evaluated factor
  rounded to ten digits.

`--case-file` selects the workload of a standalone validation and overrides an
exported `BENCH_CASE_FILE`, which prepared suites set.

Counts alone never qualify a run. The digest is the task's equivalence field, so
`base` and `candidate` are compared only when they produce the identical
grouping. The certificates were produced live, identically at 1 and 8 threads,
on GammaLoop `8cbb1f275d1e` (main) and `b071009f8c14` (PR #435), as each case's
`provenance.certified_with` records. The pinned revisions rebase these onto
GammaLoop #452, which changes only `idenso` BMHV code; PR #435's patch is
otherwise unchanged except for a CI-script docstring. The certificates have not
been re-run on the pinned revisions. A future revision that renames, reorders or
regroups diagrams, or changes the embedded model or its parameter values,
changes the digest and needs a new definition version.
