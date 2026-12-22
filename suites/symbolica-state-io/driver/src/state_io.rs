//! Gammabench driver: Symbolica `State::export` / `State::import` through a
//! plain `File` or GammaLoop PR #430's 256 KiB `BufWriter` / `BufReader`.
//!
//! `run` orchestrates one sample in two fresh child processes, as GammaLoop
//! saves a state in one process and loads it in another: `export` registers
//! the symbol table (untimed) and times writing `symbolica_state.bin`;
//! `import` times reading it into a fresh registry. The parent hashes the
//! written bytes, checks both registries and prints one RESULT line.

#[path = "common.rs"]
#[allow(dead_code)]
mod common;

use std::fs::File;
use std::io::{BufReader, BufWriter, ErrorKind, Write};
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::time::Instant;

use symbolica::state::State;

const VERSION: &str = "gammabench-symbolica-state-io driver 1 (symbolica community ea07d9ab)";
/// `SYMBOLICA_STATE_IO_BUFFER` of `crates/gammaloop-api/src/state.rs` (PR #430).
const SYMBOLICA_STATE_IO_BUFFER: usize = 256 * 1024;
const STATE_FILE: &str = "symbolica_state.bin";

#[derive(Clone, Copy)]
enum Variant {
    Unbuffered,
    Buffered,
}

impl Variant {
    fn parse(value: &str) -> Result<Variant, String> {
        match value {
            "unbuffered-file" => Ok(Variant::Unbuffered),
            "buffered-256k" => Ok(Variant::Buffered),
            other => Err(format!("unknown variant {other:?}")),
        }
    }

    fn name(self) -> &'static str {
        match self {
            Variant::Unbuffered => "unbuffered-file",
            Variant::Buffered => "buffered-256k",
        }
    }

    fn buffer_bytes(self) -> usize {
        match self {
            Variant::Unbuffered => 0,
            Variant::Buffered => SYMBOLICA_STATE_IO_BUFFER,
        }
    }
}

/// Read- and write-syscall counters of this process (`/proc/self/io`), each
/// `None` where the kernel does not provide it.
fn io_syscalls() -> (Option<u64>, Option<u64>) {
    let text = std::fs::read_to_string("/proc/self/io").unwrap_or_default();
    let field = |name: &str| text.lines().find_map(|line| line.strip_prefix(name)?.trim().parse().ok());
    (field("syscr:"), field("syscw:"))
}

/// The `CHILD` value of a counter's increase: a count, or `none` if unavailable.
fn syscall_delta(before: Option<u64>, after: Option<u64>) -> String {
    after
        .zip(before)
        .and_then(|(after, before)| after.checked_sub(before))
        .map_or_else(|| "none".to_owned(), |count| count.to_string())
}

/// Child: register the table, then time creating and writing the state file.
fn export(variant: Variant, count: usize, path: &str) -> Result<(), String> {
    common::register(count);
    let (registered, digest) = common::registry_digest();
    let (_, writes_before) = io_syscalls();
    let start = Instant::now();
    match variant {
        Variant::Unbuffered => {
            // Pre-#430: `State::export(&mut File::create(..)?)`.
            let mut state_file = File::create(path).map_err(|e| e.to_string())?;
            State::export(&mut state_file).map_err(|e| e.to_string())?;
        }
        Variant::Buffered => {
            // PR #430: 256 KiB `BufWriter` and an explicit flush.
            let mut state_file =
                BufWriter::with_capacity(SYMBOLICA_STATE_IO_BUFFER, File::create(path).map_err(|e| e.to_string())?);
            State::export(&mut state_file).map_err(|e| e.to_string())?;
            Write::flush(&mut state_file).map_err(|e| e.to_string())?;
        }
    }
    let export_ns = start.elapsed().as_nanos();
    let (_, writes_after) = io_syscalls();
    println!(
        "CHILD ns={export_ns} registered={registered} digest={digest} syscalls={}",
        syscall_delta(writes_before, writes_after)
    );
    Ok(())
}

/// Child: time opening and importing the state into a fresh registry, then
/// verify every table symbol.
fn import(variant: Variant, count: usize, path: &str) -> Result<(), String> {
    // Initialise Symbolica's built-in registry (and licence check) untimed.
    let builtin = State::symbol_iter().count();
    let (reads_before, _) = io_syscalls();
    let start = Instant::now();
    match variant {
        Variant::Unbuffered => {
            State::import(&mut File::open(path).map_err(|e| e.to_string())?, None).map_err(|e| e.to_string())?;
        }
        Variant::Buffered => {
            let mut state_reader =
                BufReader::with_capacity(SYMBOLICA_STATE_IO_BUFFER, File::open(path).map_err(|e| e.to_string())?);
            State::import(&mut state_reader, None).map_err(|e| e.to_string())?;
        }
    }
    let import_ns = start.elapsed().as_nanos();
    let (reads_after, _) = io_syscalls();
    let verified = common::verify(count)?;
    let (registered, digest) = common::registry_digest();
    println!(
        "CHILD ns={import_ns} registered={registered} digest={digest} syscalls={} verified={verified} builtin={builtin}",
        syscall_delta(reads_before, reads_after)
    );
    Ok(())
}

fn child(mode: &str, variant: Variant, count: usize, path: &str) -> Result<Vec<(String, String)>, String> {
    let output = Command::new(std::env::current_exe().map_err(|e| e.to_string())?)
        .args([mode, variant.name(), &count.to_string(), path])
        .stdin(Stdio::null())
        .stderr(Stdio::inherit())
        .output()
        .map_err(|e| format!("cannot start {mode} child: {e}"))?;
    if !output.status.success() {
        return Err(format!("{mode} child failed: {}", output.status));
    }
    let stdout = String::from_utf8_lossy(&output.stdout);
    let line = stdout
        .lines()
        .find_map(|line| line.strip_prefix("CHILD "))
        .ok_or(format!("{mode} child printed no CHILD line"))?;
    Ok(line
        .split_whitespace()
        .filter_map(|pair| pair.split_once('='))
        .map(|(k, v)| (k.to_owned(), v.to_owned()))
        .collect())
}

fn field<'a>(values: &'a [(String, String)], key: &str) -> Result<&'a str, String> {
    values.iter().find(|(k, _)| k == key).map(|(_, v)| v.as_str()).ok_or(format!("child omitted {key}"))
}

fn number(values: &[(String, String)], key: &str) -> Result<i128, String> {
    field(values, key)?.parse().map_err(|_| format!("child {key} is not a number"))
}

/// A child's syscall count as JSON: an integer, or `null` if unavailable.
fn syscalls_json(values: &[(String, String)]) -> Result<String, String> {
    match field(values, "syscalls")? {
        "none" => Ok("null".to_owned()),
        _ => number(values, "syscalls").map(|count| count.to_string()),
    }
}

/// `WORKDIR/state`, created exclusively by this invocation. Cleanup, on success
/// or on any error, removes only the state file and the then empty directory.
struct StateDirectory {
    directory: PathBuf,
    file: PathBuf,
    present: bool,
}

impl StateDirectory {
    /// Fails, touching nothing, if `WORKDIR/state` already exists.
    fn create(workdir: &str) -> Result<StateDirectory, String> {
        let directory = Path::new(workdir).join("state");
        std::fs::create_dir(&directory).map_err(|e| format!("cannot create {}: {e}", directory.display()))?;
        Ok(StateDirectory { file: directory.join(STATE_FILE), directory, present: true })
    }

    fn remove(&mut self) -> Result<(), String> {
        self.present = false;
        match std::fs::remove_file(&self.file) {
            // The export child may have failed before creating the file.
            Err(e) if e.kind() != ErrorKind::NotFound => {
                return Err(format!("cannot remove {}: {e}", self.file.display()));
            }
            _ => {}
        }
        std::fs::remove_dir(&self.directory).map_err(|e| format!("cannot remove {}: {e}", self.directory.display()))
    }
}

impl Drop for StateDirectory {
    fn drop(&mut self) {
        if self.present {
            if let Err(message) = self.remove() {
                eprintln!("symbolica-state-io: {message}");
            }
        }
    }
}

fn run(variant: Variant, case: &str, workdir: &str) -> Result<(), String> {
    let [count] = common::read_case(case, &["symbols"])?[..] else { unreachable!() };
    let mut state = StateDirectory::create(workdir)?;
    let path = state.file.to_str().ok_or("non-UTF-8 work directory")?;

    let exported = child("export", variant, count, path)?;
    let bytes = std::fs::read(path).map_err(|e| format!("cannot read {STATE_FILE}: {e}"))?;
    let state_sha256 = common::sha256(&bytes);
    let imported = child("import", variant, count, path)?;
    // The file is reproducible from its recorded SHA-256; do not retain it.
    state.remove()?;

    let export_digest = field(&exported, "digest")?;
    if field(&imported, "digest")? != export_digest {
        return Err("the imported registry differs from the exported registry".to_owned());
    }
    if number(&imported, "registered")? != number(&exported, "registered")? {
        return Err("the imported registry has a different number of symbols".to_owned());
    }
    let export_ns = number(&exported, "ns")?;
    let import_ns = number(&imported, "ns")?;
    println!(
        "RESULT {{\"variant\":\"{}\",\"buffer_bytes\":{},\"symbols\":{count},\"registered_symbols\":{},\
\"builtin_symbols\":{},\"verified_symbols\":{},\"state_bytes\":{},\"state_sha256\":\"{state_sha256}\",\
\"registry_sha256\":\"{export_digest}\",\"export_write_syscalls\":{},\"import_read_syscalls\":{},\
\"export_ns\":{export_ns},\"import_ns\":{import_ns},\"roundtrip_ns\":{}}}",
        variant.name(),
        variant.buffer_bytes(),
        number(&exported, "registered")?,
        number(&imported, "builtin")?,
        number(&imported, "verified")?,
        bytes.len(),
        syscalls_json(&exported)?,
        syscalls_json(&imported)?,
        export_ns + import_ns,
    );
    Ok(())
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    let arguments: Vec<&str> = args.iter().skip(1).map(String::as_str).collect();
    let result = match arguments.as_slice() {
        ["--version"] => {
            println!("{VERSION}");
            Ok(())
        }
        ["run", variant, case, workdir] => Variant::parse(variant).and_then(|v| run(v, case, workdir)),
        [mode @ ("export" | "import"), variant, count, path] => {
            let count = count.parse().map_err(|_| "invalid symbol count".to_owned());
            Variant::parse(variant).and_then(|v| {
                let count = count?;
                if *mode == "export" { export(v, count, path) } else { import(v, count, path) }
            })
        }
        _ => Err("usage: symbolica-state-io run VARIANT CASE.txt WORKDIR | --version".to_owned()),
    };
    if let Err(message) = result {
        eprintln!("symbolica-state-io: {message}");
        std::process::exit(1);
    }
}
