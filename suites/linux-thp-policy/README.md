# Linux THP policy: allocator arena churn

Registered in the `cli-runtime` family. This benchmark measures the kernel cost
of allocator-like anonymous-memory churn under a process Transparent Huge Page
(THP) policy. Linux only.

It corresponds to GammaLoop PR #430 (`perf/cli-thp-profile-buffered-state`,
head `73fb474eea7a4b829935daaf84f837a3fb0cfbc6`, base
`ec5210a53ada24297337aa0a6f8da92548bd321a`), commit `8f5226972f`
"perf(cli): disable Transparent Huge Pages early on Linux, add --allow-thp".
On multi-GB runs, THP page faults and compaction can dominate kernel (`sys`)
time, so the `gammaloop` executable now sets `PR_SET_THP_DISABLE` from an
`.init_array.00101` constructor, before `main` and before any allocator maps
its first arenas. `--allow-thp` or `GAMMALOOP_ALLOW_THP=1` keeps the kernel
policy.

## What is measured

`driver/main.rs` uses only `std` and a few libc symbols (`prctl`, `mmap`,
`munmap`, `madvise`, `getrusage`). The recipe compiles it twice with `rustc`:

| Variant | Binary |
| --- | --- |
| `thp-allowed` | No constructor: the kernel's policy, as the CLI before #430 or with `--allow-thp`. |
| `thp-disabled` | `--cfg thp_disable_ctor` links PR #430's constructor: `getenv("GAMMALOOP_ALLOW_THP")`, the same value parser, then `prctl(PR_SET_THP_DISABLE, 1, 0, 0, 0)` in `.init_array.00101`. |

Each round maps 2 MiB-aligned private anonymous arenas and advises them
`MADV_HUGEPAGE`, as an allocator that asks for huge pages does. It faults and
fills every word with a deterministic pattern, releases 1 MiB at offset 512 KiB
of every 2 MiB stride with `MADV_DONTNEED` (cutting through any huge page, as a
fragmented allocator trim does), refaults and rewrites those pages, folds the
contents into a checksum and unmaps the arenas.

- `alloc_churn_ns`: monotonic wall time of all timed rounds.
- `sys_ns`: kernel CPU time (`ru_stime`) across the same rounds.
- `minor_faults`: minor page faults (`ru_minflt`) across the same rounds.
- `peak_rss_bytes`: the process high-water mark (`ru_maxrss`) at exit.
- Hyperfine 2.0.0 separately measures the complete process as `process_wall_ns`.

Before the clock, the driver reads `THP_enabled` from `/proc/self/status` and
runs one untimed probe round of the same work, sampling `AnonHugePages` from
`/proc/self/smaps_rollup` while its arenas are faulted. If either value cannot be
read, the run fails instead of reporting zero. The first timed round must
reproduce the probe round's fold.

## Workload

`arena-churn-256m`: four 16 MiB arenas per round and four timed rounds, 256 MiB
mapped and 128 MiB released and refaulted in total.

## Correctness

Both variants must fold bitwise identical arena contents (`checksum`, with the
arena geometry), which gates every comparison. Each task's `expected` fields also
pin the policy the process actually ran with:

- `thp-allowed`: no constructor, `thp_policy_status` `default`, `THP_enabled` 1.
- `thp-disabled`: the constructor ran and succeeded (`disabled`), `THP_enabled`
  0, and the probe round saw no `AnonHugePages`.

`PR_SET_THP_DISABLE` is inherited across `fork` and `execve`. A run launched
from a THP-disabled parent, or with `GAMMALOOP_ALLOW_THP` set, therefore fails
these gates instead of measuring the wrong policy.

## Fidelity and limits

- The workload models an allocator; it is not GammaLoop's own allocation
  pattern. GammaLoop's real effect depends on its allocator, heap sizes and run
  length.
- THP behaviour depends on the host: the RESULT line records the
  `transparent_hugepage/enabled` and `defrag` settings and the probe round's
  `AnonHugePages`, but these are evidence, not gates. With `madvise` THP and
  `madvise` defrag, a faulting `MADV_HUGEPAGE` arena stalls in direct
  compaction when free huge pages are scarce. On one busy 384-core host the
  same `thp-allowed` process took 0.4 s with huge pages available and up to
  8.5 s (almost all `sys`) when compaction stalled; `thp-disabled` stayed near
  0.55 s. Report the host state with any capture.
- On a host with THP set to `never`, both variants use base pages.
- On non-Linux systems the drivers print their version and exit unsupported.

## Run

```sh
nix build .#linux-thp-policy
nix run .#linux-thp-policy -- results/linux-thp-policy-run --repeats 15 --warmups 1
nix run .#gammabench -- verify results/linux-thp-policy-run
nix run .#gammabench -- report results/linux-thp-policy-run \
  --output results/linux-thp-policy-report --baseline thp-allowed
```

Do not set `GAMMALOOP_ALLOW_THP` for this benchmark.
