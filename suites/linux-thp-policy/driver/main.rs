//! Gammabench driver: anonymous-arena churn under a process THP policy.
//!
//! One source, two binaries. Compiled with `--cfg thp_disable_ctor`, the binary
//! links GammaLoop PR #430's early `.init_array.00101` constructor, which calls
//! `prctl(PR_SET_THP_DISABLE, 1, 0, 0, 0)` before `main` unless
//! `GAMMALOOP_ALLOW_THP` opts back in. Without that cfg the binary keeps the
//! kernel's default THP policy, as the `gammaloop` CLI did before PR #430.
//!
//! Only `std` and a few libc symbols are used: no external crates.

const VERSION: &str = "gammabench-linux-thp-policy driver 1";

const VARIANT: &str = if cfg!(thp_disable_ctor) { "thp-disabled" } else { "thp-allowed" };

#[cfg(not(target_os = "linux"))]
fn main() {
    if std::env::args().nth(1).as_deref() == Some("--version") {
        println!("{VERSION} ({VARIANT})");
        return;
    }
    eprintln!("linux-thp-policy: unsupported platform; PR_SET_THP_DISABLE and THP require Linux");
    std::process::exit(3);
}

#[cfg(target_os = "linux")]
fn main() {
    if let Err(message) = linux::run() {
        eprintln!("linux-thp-policy: {message}");
        std::process::exit(1);
    }
}

/// The PR #430 constructor, kept as in `crates/gammaloop-api/src/cli.rs`
/// (status reporting reduced to an atomic the driver prints).
#[cfg(all(target_os = "linux", thp_disable_ctor))]
mod early_thp_disable {
    use std::ffi::{CStr, c_char, c_int, c_ulong};
    use std::sync::atomic::{AtomicI32, Ordering};

    const PR_SET_THP_DISABLE: c_int = 41;
    const ALLOW_THP_ENV: &CStr = c"GAMMALOOP_ALLOW_THP";

    pub const STATUS_DEFAULT_POLICY: i32 = 0;
    pub const STATUS_DISABLED: i32 = 1;
    pub const STATUS_PRCTL_FAILED: i32 = 2;
    pub const STATUS_INVALID_ENV: i32 = 3;

    pub static STATUS: AtomicI32 = AtomicI32::new(STATUS_DEFAULT_POLICY);

    unsafe extern "C" {
        fn getenv(name: *const c_char) -> *const c_char;
        fn prctl(option: c_int, ...) -> c_int;
    }

    fn parse_allow_thp(value: &[u8]) -> Option<bool> {
        let value = value.trim_ascii();
        let is = |word: &[u8]| value.eq_ignore_ascii_case(word);
        if value.is_empty() || is(b"0") || is(b"false") || is(b"no") || is(b"off") {
            Some(false)
        } else if is(b"1") || is(b"true") || is(b"yes") || is(b"on") {
            Some(true)
        } else {
            None
        }
    }

    /// Runs before `main`: it may neither allocate nor touch Rust's `std::env`.
    extern "C" fn disable_thp_early() {
        // SAFETY: the environment is initialised before `.init_array` runs.
        let raw = unsafe { getenv(ALLOW_THP_ENV.as_ptr()) };
        let allow_thp = if raw.is_null() {
            false
        } else {
            // SAFETY: `getenv` returns a NUL-terminated string.
            match parse_allow_thp(unsafe { CStr::from_ptr(raw) }.to_bytes()) {
                Some(allow) => allow,
                None => {
                    STATUS.store(STATUS_INVALID_ENV, Ordering::Relaxed);
                    return;
                }
            }
        };
        if allow_thp {
            return;
        }
        let one: c_ulong = 1;
        let zero: c_ulong = 0;
        // SAFETY: only toggles a per-process flag; unused arguments are zero.
        let rc = unsafe { prctl(PR_SET_THP_DISABLE, one, zero, zero, zero) };
        STATUS.store(
            if rc == 0 { STATUS_DISABLED } else { STATUS_PRCTL_FAILED },
            Ordering::Relaxed,
        );
    }

    #[used]
    #[unsafe(link_section = ".init_array.00101")]
    static GAMMALOOP_CLI_DISABLE_THP: extern "C" fn() = disable_thp_early;
}

#[cfg(target_os = "linux")]
mod linux {
    use std::collections::BTreeMap;
    use std::ffi::{c_int, c_long, c_void};
    use std::time::Instant;

    const PROT_READ: c_int = 1;
    const PROT_WRITE: c_int = 2;
    const MAP_PRIVATE: c_int = 0x02;
    const MAP_ANONYMOUS: c_int = 0x20;
    const MADV_DONTNEED: c_int = 4;
    const MADV_HUGEPAGE: c_int = 14;
    const RUSAGE_SELF: c_int = 0;
    const HUGE: usize = 2 << 20;
    const PAGE: usize = 4096;

    #[repr(C)]
    #[derive(Clone, Copy)]
    struct Timeval {
        sec: c_long,
        usec: c_long,
    }

    #[repr(C)]
    #[derive(Clone, Copy)]
    struct Rusage {
        utime: Timeval,
        stime: Timeval,
        maxrss: c_long,
        ixrss: c_long,
        idrss: c_long,
        isrss: c_long,
        minflt: c_long,
        majflt: c_long,
        nswap: c_long,
        inblock: c_long,
        oublock: c_long,
        msgsnd: c_long,
        msgrcv: c_long,
        nsignals: c_long,
        nvcsw: c_long,
        nivcsw: c_long,
    }

    unsafe extern "C" {
        fn mmap(addr: *mut c_void, len: usize, prot: c_int, flags: c_int, fd: c_int, off: i64)
        -> *mut c_void;
        fn munmap(addr: *mut c_void, len: usize) -> c_int;
        fn madvise(addr: *mut c_void, len: usize, advice: c_int) -> c_int;
        fn getrusage(who: c_int, usage: *mut Rusage) -> c_int;
    }

    fn rusage() -> Rusage {
        let mut usage = std::mem::MaybeUninit::<Rusage>::zeroed();
        // SAFETY: `usage` is a writable, correctly sized `struct rusage`.
        let rc = unsafe { getrusage(RUSAGE_SELF, usage.as_mut_ptr()) };
        assert_eq!(rc, 0, "getrusage failed");
        // SAFETY: initialised by the successful call (and zeroed before).
        unsafe { usage.assume_init() }
    }

    fn ns(t: Timeval) -> i128 {
        t.sec as i128 * 1_000_000_000 + t.usec as i128 * 1_000
    }

    #[derive(Debug)]
    struct Workload {
        arenas: usize,
        arena_bytes: usize,
        rounds: usize,
        release_bytes: usize,
        release_stride: usize,
        release_offset: usize,
    }

    fn parse_workload(path: &str) -> Result<Workload, String> {
        let text = std::fs::read_to_string(path).map_err(|e| format!("cannot read {path}: {e}"))?;
        let mut values = BTreeMap::new();
        for line in text.lines() {
            let line = line.trim();
            if line.is_empty() || line.starts_with('#') {
                continue;
            }
            let (key, value) = line.split_once('=').ok_or(format!("invalid line {line:?}"))?;
            let value: usize = value.trim().parse().map_err(|_| format!("invalid value in {line:?}"))?;
            if values.insert(key.trim().to_owned(), value).is_some() {
                return Err(format!("duplicate key {key:?}"));
            }
        }
        let mut take = |key: &str| values.remove(key).ok_or(format!("missing {key}"));
        let workload = Workload {
            arenas: take("arenas")?,
            arena_bytes: take("arena_kib")? * 1024,
            rounds: take("rounds")?,
            release_bytes: take("release_kib")? * 1024,
            release_stride: take("release_stride_kib")? * 1024,
            release_offset: take("release_offset_kib")? * 1024,
        };
        if let Some(key) = values.keys().next() {
            return Err(format!("unknown key {key:?}"));
        }
        let valid = workload.arenas > 0
            && workload.rounds > 0
            && workload.arena_bytes > 0
            && workload.arena_bytes % HUGE == 0
            && workload.release_bytes % PAGE == 0
            && workload.release_offset % PAGE == 0
            && workload.release_stride > 0
            && workload.release_offset + workload.release_bytes <= workload.release_stride
            && workload.arena_bytes % workload.release_stride == 0;
        if !valid {
            return Err(format!("inconsistent workload {workload:?}"));
        }
        Ok(workload)
    }

    /// A 2 MiB-aligned private anonymous mapping, as an allocator arena.
    struct Arena {
        base: *mut u64,
        bytes: usize,
    }

    impl Arena {
        fn map(bytes: usize, hint_hugepage: bool, madvise_errors: &mut u64) -> Arena {
            let len = bytes + HUGE;
            // SAFETY: fresh anonymous private mapping; checked below.
            let raw = unsafe {
                mmap(std::ptr::null_mut(), len, PROT_READ | PROT_WRITE, MAP_PRIVATE | MAP_ANONYMOUS, -1, 0)
            };
            assert!(raw as isize != -1, "mmap failed");
            let start = raw as usize;
            let aligned = (start + HUGE - 1) & !(HUGE - 1);
            // SAFETY: trimming the unaligned head and tail of our own mapping.
            unsafe {
                if aligned > start {
                    munmap(raw, aligned - start);
                }
                let tail = start + len - (aligned + bytes);
                if tail > 0 {
                    munmap((aligned + bytes) as *mut c_void, tail);
                }
                if hint_hugepage && madvise(aligned as *mut c_void, bytes, MADV_HUGEPAGE) != 0 {
                    *madvise_errors += 1;
                }
            }
            Arena { base: aligned as *mut u64, bytes }
        }

        fn words(&mut self) -> &mut [u64] {
            // SAFETY: the mapping is readable/writable for `bytes` and exclusively ours.
            unsafe { std::slice::from_raw_parts_mut(self.base, self.bytes / 8) }
        }
    }

    impl Drop for Arena {
        fn drop(&mut self) {
            // SAFETY: unmapping exactly the aligned mapping we own.
            unsafe { munmap(self.base as *mut c_void, self.bytes) };
        }
    }

    fn mix(mut x: u64) -> u64 {
        x = x.wrapping_add(0x9E37_79B9_7F4A_7C15);
        x = (x ^ (x >> 30)).wrapping_mul(0xBF58_476D_1CE4_E5B9);
        x = (x ^ (x >> 27)).wrapping_mul(0x94D0_49BB_1331_11EB);
        x ^ (x >> 31)
    }

    /// One allocator-like round: map arenas, fault and fill them, release a
    /// fragmented subrange of every stride (as a malloc trim does), refault and
    /// rewrite those pages, fold the contents and unmap. Returns the fold; only
    /// reading `AnonHugePages` for a `probe` can fail.
    fn round(
        w: &Workload,
        index: usize,
        madvise_errors: &mut u64,
        probe: Option<&mut u64>,
    ) -> Result<u64, String> {
        let mut arenas: Vec<Arena> = (0..w.arenas).map(|_| Arena::map(w.arena_bytes, true, madvise_errors)).collect();
        for (a, arena) in arenas.iter_mut().enumerate() {
            let seed = ((index as u64) << 40) ^ ((a as u64) << 32);
            for (i, word) in arena.words().iter_mut().enumerate() {
                *word = mix(seed ^ i as u64);
            }
        }
        if let Some(probe) = probe {
            *probe = (*probe).max(anon_huge_bytes()?);
        }
        let release_words = w.release_bytes / 8;
        for (a, arena) in arenas.iter_mut().enumerate() {
            let base = arena.base as usize;
            let mut offset = w.release_offset;
            while offset + w.release_bytes <= arena.bytes {
                // SAFETY: page-aligned subrange of our own mapping.
                unsafe { madvise((base + offset) as *mut c_void, w.release_bytes, MADV_DONTNEED) };
                offset += w.release_stride;
            }
            let seed = ((index as u64) << 40) ^ ((a as u64) << 32) ^ 0x5EED;
            let words = arena.words();
            let mut offset = w.release_offset / 8;
            while offset + release_words <= words.len() {
                // Released pages read back as zero; refault them by writing.
                for (i, word) in words[offset..offset + release_words].iter_mut().enumerate() {
                    debug_assert_eq!(*word, 0);
                    *word = mix(seed ^ (offset + i) as u64) ^ *word;
                }
                offset += w.release_stride / 8;
            }
        }
        let mut fold = index as u64;
        for arena in arenas.iter_mut() {
            for &word in arena.words().iter() {
                fold = (fold.rotate_left(5) ^ word).wrapping_mul(0x100_0000_01B3);
            }
        }
        drop(arenas);
        Ok(fold)
    }

    /// An unobservable value is an error, never zero: zero is what the
    /// `thp-disabled` variant is gated on.
    fn anon_huge_bytes() -> Result<u64, String> {
        const PATH: &str = "/proc/self/smaps_rollup";
        let text = std::fs::read_to_string(PATH).map_err(|e| format!("cannot read {PATH}: {e}"))?;
        text.lines()
            .find_map(|line| line.strip_prefix("AnonHugePages:"))
            .and_then(|rest| rest.trim().strip_suffix("kB")?.trim().parse::<u64>().ok())
            .map(|kib| kib * 1024)
            .ok_or(format!("no valid AnonHugePages in {PATH}"))
    }

    fn status_field(name: &str) -> Option<String> {
        let text = std::fs::read_to_string("/proc/self/status").ok()?;
        text.lines()
            .find_map(|line| line.strip_prefix(name)?.strip_prefix(':').map(|v| v.trim().to_owned()))
    }

    fn sysfs_choice(path: &str) -> String {
        let text = std::fs::read_to_string(path).unwrap_or_default();
        text.split_whitespace()
            .find_map(|word| word.strip_prefix('[')?.strip_suffix(']').map(str::to_owned))
            .unwrap_or_else(|| "unavailable".to_owned())
    }

    #[cfg(thp_disable_ctor)]
    fn policy() -> (&'static str, bool, &'static str) {
        use super::early_thp_disable::*;
        let status = match STATUS.load(std::sync::atomic::Ordering::Relaxed) {
            STATUS_DISABLED => "disabled",
            STATUS_PRCTL_FAILED => "prctl-failed",
            STATUS_INVALID_ENV => "invalid-env",
            _ => "default",
        };
        ("thp-disabled", true, status)
    }

    #[cfg(not(thp_disable_ctor))]
    fn policy() -> (&'static str, bool, &'static str) {
        ("thp-allowed", false, "default")
    }

    pub fn run() -> Result<(), String> {
        let args: Vec<String> = std::env::args().collect();
        if args.get(1).map(String::as_str) == Some("--version") {
            println!("{} ({})", super::VERSION, super::VARIANT);
            return Ok(());
        }
        let [_, case] = args.as_slice() else {
            return Err("usage: linux-thp-policy WORKLOAD.txt | --version".to_owned());
        };
        let workload = parse_workload(case)?;
        let (variant, ctor, policy_status) = policy();
        // Recorded before any workload memory exists: the process policy
        // fixed by the (absent or present) pre-main constructor.
        let thp_enabled: u64 = status_field("THP_enabled")
            .ok_or("THP_enabled missing from /proc/self/status")?
            .parse()
            .map_err(|_| "invalid THP_enabled")?;

        let mut madvise_errors = 0u64;
        // Untimed probe round: the same work, sampling AnonHugePages while
        // the arenas are faulted. Its fold must match the first timed round.
        let mut probe_anon_huge = 0u64;
        let probe_fold = round(&workload, 0, &mut madvise_errors, Some(&mut probe_anon_huge))?;

        let before = rusage();
        let start = Instant::now();
        let mut checksum = 0xCBF2_9CE4_8422_2325u64;
        let mut folds = Vec::with_capacity(workload.rounds);
        for index in 0..workload.rounds {
            let fold = round(&workload, index, &mut madvise_errors, None)?;
            folds.push(fold);
            checksum = (checksum ^ fold).wrapping_mul(0x100_0000_01B3);
        }
        let alloc_churn_ns = start.elapsed().as_nanos();
        let after = rusage();
        if folds[0] != probe_fold {
            return Err("timed round 0 differs from the untimed probe round".to_owned());
        }

        let mapped_bytes = (workload.arenas * workload.arena_bytes * workload.rounds) as u64;
        let released_per_arena = workload.arena_bytes / workload.release_stride * workload.release_bytes;
        println!(
            "RESULT {{\"variant\":\"{variant}\",\"thp_disable_ctor\":{ctor},\"thp_policy_status\":\"{policy_status}\",\
\"thp_enabled\":{thp_enabled},\"host_thp_enabled\":\"{}\",\"host_thp_defrag\":\"{}\",\
\"probe_anon_huge_bytes\":{probe_anon_huge},\"madvise_hugepage_errors\":{madvise_errors},\
\"arenas\":{},\"arena_bytes\":{},\"rounds\":{},\"mapped_bytes\":{mapped_bytes},\
\"released_bytes\":{},\"checksum\":\"{checksum:016x}\",\
\"alloc_churn_ns\":{alloc_churn_ns},\"sys_ns\":{},\"user_ns\":{},\"minor_faults\":{},\"peak_rss_bytes\":{}}}",
            sysfs_choice("/sys/kernel/mm/transparent_hugepage/enabled"),
            sysfs_choice("/sys/kernel/mm/transparent_hugepage/defrag"),
            workload.arenas,
            workload.arena_bytes,
            workload.rounds,
            (released_per_arena * workload.arenas * workload.rounds) as u64,
            ns(after.stime) - ns(before.stime),
            ns(after.utime) - ns(before.utime),
            after.minflt - before.minflt,
            after.maxrss as i128 * 1024,
        );
        Ok(())
    }
}
