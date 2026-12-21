# Fixture and run-card attribution and provenance

The graph files and run cards come from the GammaLoop repository,
<https://github.com/alphal00p/gammaloop>. GammaLoop states that there are no
usage restrictions for GammaLoop (repository `LICENSE`); they are retained
here only as frozen benchmark inputs, so every measured GammaLoop revision
reads the same bytes.

The sources are GammaLoop's fast-lane performance cases
(`benchmarks/performance/`) at the PR #438 review head
`432150124223d0cea7d916a97c83897be7403fe1`
(`perf/generation-expression-source-and-dual-share`, on top of `main`
`8cbb1f275d1ed9011bd37790292e0671e9b6c332`). PR #438 adds the GL297 graph and
both cards; the GL1 graph is identical on `main`.

## Graphs (unmodified copies)

| Fixture | GammaLoop source | Last changed in | SHA-256 |
| --- | --- | --- | --- |
| `epem-tth-gl297.dot` | `benchmarks/performance/epem-tth-gl297.dot` | PR #438 (`ci(performance): gate GL297 NNLO generation and evaluation`) | `a1e41ec099968393d948ffbd15ae09e97d172604713f742dee08ae319eedef8d` |
| `gluon-self-energy-gl1.dot` | `benchmarks/performance/gluon-self-energy-gl1.dot` | `2e22d46aae` | `4bc9a0cb21e147ef8f4927b6d9276d3f18b7fb8c9cbc380034ac7192dc9994dd` |

## Run cards (`../cards/`)

Each card is GammaLoop's card with one deliberate change: the `import graphs`
path names the file in the sample work directory instead of
`benchmarks/performance/`. Every other command and setting is byte-identical.

| Card | GammaLoop source | Source SHA-256 | Card SHA-256 |
| --- | --- | --- | --- |
| `gl297-nnlo-thresholds.toml` | `benchmarks/performance/epem-tth-gl297-evaluators.toml` (PR #438) | `86c493a366533a78221898cc6d307871b192744811f47cdff77dfbf6ff20b7c5` | `769035ed9034d4f4bbb8f4d932409634107382b445abebab9dec8df5417b8a4f` |
| `gl1-thermal-tensors.toml` | `benchmarks/performance/gluon-self-energy-thermal-tensors.toml` (PR #438) | `79b7a7f46130f3f0ec2186cdee465f7b8361c1e71c401453fd4ec48c8f89edd4` | `05e970cbcfc6a556e056e37b3d55138935eccd767b99bd488bcd63a04e025ee2` |

The fixed x-space points in `../reference.json` are the corpus points of the
same cases in GammaLoop's `benchmarks/performance/suite.toml`
(`nnlo-thresholds`, `thermal-tensors`).
