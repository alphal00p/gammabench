# Symbolica state save/load I/O

Registered in the `cli-runtime` family. This benchmark measures how GammaLoop
writes and reads `symbolica_state.bin`, the Symbolica registry it saves with
every state folder (`crates/gammaloop-api/src/state.rs`).

It corresponds to GammaLoop PR #430 (`perf/cli-thp-profile-buffered-state`,
head `73fb474eea7a4b829935daaf84f837a3fb0cfbc6`, base
`ec5210a53ada24297337aa0a6f8da92548bd321a`), commit `143931b956`
"perf(state): buffer symbolica_state.bin export and import". Symbolica's state
(de)serialisation issues one small `write`/`read` per field, so through a bare
`File` every field is a system call.

## What is measured

The driver in `driver/` links Symbolica `community` at `ea07d9ab`, the revision
GammaLoop locks, from a committed subset of GammaLoop's `Cargo.lock`. It is
built with GammaLoop's `release` profile (fat LTO). Each sample runs in two
fresh child processes, as GammaLoop saves a state in one process and loads it
in another:

| Variant | Writer / reader |
| --- | --- |
| `unbuffered-file` | Before #430: `State::export(&mut File::create(..)?)` and `State::import(&mut File::open(..)?, None)`. |
| `buffered-256k` | PR #430: `BufWriter::with_capacity(256 * 1024, File::create(..)?)` with an explicit `flush()`, and `BufReader::with_capacity(256 * 1024, File::open(..)?)`. |

- `export_ns`: in the export process, `File::create`, `State::export` of the
  complete registry, the flush (buffered) and closing the file. Registering the
  symbol table happens first, outside the clock.
- `import_ns`: in a fresh import process whose registry holds only Symbolica's
  57 built-in symbols, `File::open`, `State::import` and closing the file.
  Symbolica's registry initialisation and licence check run before the clock.
- `roundtrip_ns` is their sum. Hyperfine 2.0.0 separately measures the whole
  sample, both child processes included, as `process_wall_ns`.

The file is written under the sample's work directory, so it lives on the file
system of the snapshot destination, and the import usually reads it from the
page cache. The driver creates `WORKDIR/state` itself and refuses to run if it
already exists. After hashing and importing, or on an error, it removes only the
state file it wrote and that directory; the SHA-256 identifies the file.
Both child processes inherit the runtime environment, including Symbolica
licensing.

## Workloads

The symbol table in `driver/src/common.rs` mimics a GammaLoop state: Spenso
metrics (symmetric) and Levi-Civita tensors (antisymmetric), Idenso traces
(cyclesymmetric), tagged loop momenta, linear tagged propagator denominators,
aliased external momenta, model couplings, real positive masses, and a
majority of plain variables, in the namespaces `gammalooprs`, `spenso`,
`idenso` and `sm`.

- `symbols-5k`: 5000 table symbols, a 263986-byte state file.
- `symbols-25k`: 25000 table symbols, a 1329924-byte state file.

## Correctness

Every task's `expected` fields pin the exact SHA-256 and byte length of the
written `symbolica_state.bin`, the SHA-256 of the exported registry (every
symbol's id, name, namespace, attributes, tags and aliases in id order), the
registry size and the number of verified symbols. Both variants must produce the
identical values, which gates every comparison. In each sample the import
process must rebuild exactly the exported registry digest, and every table
symbol must be found by name with its attributes, tags and aliases (aliases must
resolve to their symbol).

The RESULT line also reports the write and read system calls counted from
`/proc/self/io` around each clock, or `null` where those counters are unavailable
(for example on Darwin). They are evidence only: a background licence check may
add network I/O.

## Fidelity and limits

- This is a harness around Symbolica, not a build of GammaLoop. The Nix receipt
  maps no GammaLoop source to the engine. `comparison_context.ported_from`
  records the PR and commit whose I/O code the variants reproduce, and
  `comparison_context.dependencies.symbolica` the fixed Symbolica pin.
- GammaLoop's state folder also contains model, process and manifest files; only
  `symbolica_state.bin` is measured. A real GammaLoop registry also contains
  polynomial variable lists, which this table leaves empty.
- In GammaLoop the import process has already registered its model symbols, so
  `State::import` merges into an existing registry. Here it imports into a
  fresh one, so every symbol is inserted.
- The cost of a system call depends on the kernel, the file system and the
  sandbox. On a ZFS root, 25000 symbols took about 3 s unbuffered and 0.05 s
  buffered, with 266214 export writes reduced to 6.

## Run

Symbolica's licence is read from the runtime environment only. Never put it in
flake inputs, recipes or suite files.

```sh
export SYMBOLICA_LICENSE="$(cat ~/.config/symbolica/license)"
nix build .#symbolica-state-io
nix run .#symbolica-state-io -- results/symbolica-state-io-run --repeats 15 --warmups 1
nix run .#gammabench -- verify results/symbolica-state-io-run
nix run .#gammabench -- report results/symbolica-state-io-run \
  --output results/symbolica-state-io-report --baseline unbuffered-file
```

Select one case with repeatable `--task` options, for example
`--task symbols-5k-unbuffered-file --task symbols-5k-buffered-256k`. Without a
licence Symbolica runs restricted to one thread per user; the two child
processes run one after the other, so the benchmark still works.

The driver crate is shared with [`cargo-perf-profile`](../cargo-perf-profile/README.md):
`nix/symbolica-pr430-driver.nix` builds it under GammaLoop's Cargo profiles,
`--locked --offline` against the committed `driver/Cargo.lock`. Changing a
dependency requires a deliberate lock update.
