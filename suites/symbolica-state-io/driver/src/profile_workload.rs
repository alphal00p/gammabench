//! Gammabench driver: a representative Symbolica workload, compiled under
//! each of GammaLoop's Cargo profiles (`ci-optim`, `perf`, `release`).
//!
//! Each timed iteration expands a multinomial power, combines a sum of
//! rational terms over a common denominator (multivariate polynomial GCDs),
//! differentiates the expansion and exports the full Symbolica state to
//! memory. Every iteration must reproduce the first one's canonical output.

#[path = "common.rs"]
#[allow(dead_code)]
mod common;

use std::time::Instant;

use sha2::{Digest, Sha256};
use symbolica::atom::{Atom, AtomCore, Symbol};
use symbolica::state::State;

const VERSION: &str = "gammabench-symbolica-profile-workload driver 1 (symbolica community ea07d9ab)";

struct Workload {
    symbols: usize,
    variables: usize,
    power: usize,
    fractions: usize,
    iterations: usize,
}

struct Output {
    expanded_terms: usize,
    together_terms: usize,
    derivative_terms: usize,
    state_bytes: usize,
    digest: String,
}

fn variables(table: &[Symbol], count: usize) -> Vec<Atom> {
    // Plain `gammalooprs::x*` variables of the shared table (index % 16 >= 8).
    table
        .iter()
        .enumerate()
        .filter(|(index, _)| index % 16 >= 8)
        .take(count)
        .map(|(_, symbol)| Atom::var(*symbol))
        .collect()
}

fn iteration(vars: &[Atom], w: &Workload) -> Output {
    // (1 + x1 + 2 x2 + ... + n xn)^power, expanded.
    let mut base = Atom::num(1);
    for (i, x) in vars.iter().enumerate() {
        base = base + x * Atom::num(i as i64 + 1);
    }
    let expanded = base.pow(Atom::num(w.power as i64)).expand();

    // sum_k (x_k - x_{k+1} + k) / (x_k + 2 x_{k+1} + k)^2 over a common denominator.
    let mut sum = Atom::num(0);
    for k in 0..w.fractions {
        let a = &vars[k % vars.len()];
        let b = &vars[(k + 1) % vars.len()];
        let numerator = a - b + Atom::num(k as i64 + 1);
        let denominator = (a + b * Atom::num(2) + Atom::num(k as i64 + 1)).pow(Atom::num(2));
        sum = sum + numerator / denominator;
    }
    let together = sum.together();

    let derivative = expanded.derivative(vars[0].as_view().get_symbol().unwrap());

    let mut state = Vec::new();
    State::export(&mut state).expect("state export to memory");

    let mut hasher = Sha256::new();
    for part in [&expanded, &together, &derivative] {
        hasher.update(part.to_plain_string().as_bytes());
        hasher.update(b"\n");
    }
    hasher.update(&state);
    Output {
        expanded_terms: expanded.nterms(),
        together_terms: together.nterms(),
        derivative_terms: derivative.nterms(),
        state_bytes: state.len(),
        digest: common::hex(&hasher.finalize()),
    }
}

fn run(case: &str) -> Result<(), String> {
    let [symbols, variable_count, power, fractions, iterations] =
        common::read_case(case, &["symbols", "variables", "power", "fractions", "iterations"])?[..]
    else {
        unreachable!()
    };
    let w = Workload { symbols, variables: variable_count, power, fractions, iterations };
    if w.iterations == 0 || w.variables < 2 || w.symbols < 16 * w.variables {
        return Err("inconsistent workload".to_owned());
    }
    // Symbol registration and the variable list are outside the clock.
    let table = common::register(w.symbols);
    let vars = variables(&table, w.variables);

    let start = Instant::now();
    let mut outputs = Vec::with_capacity(w.iterations);
    for _ in 0..w.iterations {
        outputs.push(iteration(&vars, &w));
    }
    let compute_ns = start.elapsed().as_nanos() / w.iterations as u128;

    let first = &outputs[0];
    if outputs.iter().any(|o| o.digest != first.digest) {
        return Err("an iteration produced different output".to_owned());
    }
    let profile = option_env!("GAMMABENCH_CARGO_PROFILE").unwrap_or("unspecified");
    let binary = std::env::current_exe().map_err(|e| e.to_string())?;
    let binary_bytes = std::fs::metadata(&binary).map_err(|e| e.to_string())?.len();
    println!(
        "RESULT {{\"profile\":\"{profile}\",\"debug_assertions\":{},\"overflow_checks\":{},\
\"symbols\":{},\"variables\":{},\"power\":{},\"fractions\":{},\"iterations\":{},\
\"expanded_terms\":{},\"together_terms\":{},\"derivative_terms\":{},\"state_bytes\":{},\
\"output_sha256\":\"{}\",\"compute_ns\":{compute_ns},\"binary_bytes\":{binary_bytes}}}",
        cfg!(debug_assertions),
        overflow_checks(),
        w.symbols,
        w.variables,
        w.power,
        w.fractions,
        w.iterations,
        first.expanded_terms,
        first.together_terms,
        first.derivative_terms,
        first.state_bytes,
        first.digest,
    );
    Ok(())
}

/// Whether this build traps integer overflow (`overflow-checks`).
fn overflow_checks() -> bool {
    let hook = std::panic::take_hook();
    std::panic::set_hook(Box::new(|_| {}));
    let trapped = std::panic::catch_unwind(|| {
        let x = std::hint::black_box(u8::MAX);
        let _ = std::hint::black_box(x + 1);
    })
    .is_err();
    std::panic::set_hook(hook);
    trapped
}

fn main() {
    let args: Vec<String> = std::env::args().collect();
    let arguments: Vec<&str> = args.iter().skip(1).map(String::as_str).collect();
    let result = match arguments.as_slice() {
        ["--version"] => {
            println!("{VERSION}; profile {}", option_env!("GAMMABENCH_CARGO_PROFILE").unwrap_or("unspecified"));
            Ok(())
        }
        [case] => run(case),
        _ => Err("usage: symbolica-profile-workload CASE.txt | --version".to_owned()),
    };
    if let Err(message) = result {
        eprintln!("symbolica-profile-workload: {message}");
        std::process::exit(1);
    }
}
