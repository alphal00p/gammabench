//! Gammabench driver: Spenso `ParamTensor` contraction of large symbolic tensors.
//!
//! Usage: `spenso-contraction CASE ITERATIONS` or `--version`.
//!
//! Every argument is checked before any clock starts. Each case builds two
//! deterministic composite `ParamTensor`s of factorised symbolic components
//! (the workloads of the footprint measurements in GammaLoop's
//! `crates/spenso/src/tensors/parametric/{grouped_contract,selector_contract}.rs`)
//! and times `Contract::contract` of the first with the second, the public
//! entry point that dispatches to any specialised kernel the measured revision
//! has. Symbolic parallelism is pinned to `SymbolicParallelism::Serial`.
//!
//! One untimed reference contraction precedes the timed ones and supplies the
//! witness. Outside the clock every timed output must be identical to the
//! reference output (storage kind, structure and every component); an output
//! that is not must have the reference's expanded canonical witness. `RESULT`
//! carries the mean clock value and the witness: the storage kind, ordered
//! slots, component counts and the SHA-256 of the symbol-order-independent
//! canonical strings of every fully expanded component in flat-index order.
//!
//! The driver uses only public Spenso and Symbolica APIs shared by GammaLoop
//! `main` and the `perf/spenso-contraction-improvements` branch, so one driver
//! and one Cargo lock build every revision.

use std::env;
use std::hint::black_box;
use std::process::ExitCode;
use std::time::{Duration, Instant};

use serde_json::json;
use sha2::{Digest, Sha256};
use spenso::contraction::Contract;
use spenso::structure::abstract_index::AbstractIndex;
use spenso::structure::concrete_index::FlatIndex;
use spenso::structure::representation::{self, Euclidean, LibrarySlot, RepName};
use spenso::structure::slot::IsAbstractSlot;
use spenso::structure::{HasStructure, OrderedStructure, TensorStructure};
use spenso::symbolic_parallelism::{SymbolicParallelism, set_symbolica_rayon_enabled};
use spenso::tensors::data::{DataTensor, DenseTensor};
use spenso::tensors::parametric::{ParamOrComposite, ParamTensor};
use symbolica::atom::{Atom, AtomCore, AtomView};
use symbolica::{function, symbol};

const VERSION: &str = "gammabench-spenso-contraction driver 1";
/// Namespace of the component symbols `x`, `y` and the tag functions.
const NAMESPACE: &str = "spenso_contraction";
const MAX_ITERATIONS: usize = 100_000;

type Slot = LibrarySlot<AbstractIndex>;
type Tensor = DataTensor<Atom, OrderedStructure>;

#[derive(Clone, Copy)]
enum Workload {
    /// `[6, 2048] x [2048, 7]`: one contracted axis, free slots concatenated.
    GroupedSingle,
    /// `[4, 4, 1024] x [4, 1024]`: one contracted axis, free slots interleaved.
    GroupedInterleaved,
    /// Dense `[32, 32]` signed permutation contracted with `[32, 8, 8]`.
    Selector,
}

impl Workload {
    fn name(self) -> &'static str {
        match self {
            Self::GroupedSingle => "grouped-single",
            Self::GroupedInterleaved => "grouped-interleaved",
            Self::Selector => "signed-permutation-selector",
        }
    }
}

/// Storage of the right operand; the left operand is always dense.
#[derive(Clone, Copy, PartialEq, Eq)]
enum Storage {
    Dense,
    /// Sparse storage keeping only the components with `flat % 4 == 0`.
    Sparse,
}

struct Case {
    id: &'static str,
    workload: Workload,
    storage: Storage,
}

const CASES: &[Case] = &[
    Case {
        id: "grouped-single-dense",
        workload: Workload::GroupedSingle,
        storage: Storage::Dense,
    },
    Case {
        id: "grouped-single-sparse",
        workload: Workload::GroupedSingle,
        storage: Storage::Sparse,
    },
    Case {
        id: "grouped-interleaved-dense",
        workload: Workload::GroupedInterleaved,
        storage: Storage::Dense,
    },
    Case {
        id: "grouped-interleaved-sparse",
        workload: Workload::GroupedInterleaved,
        storage: Storage::Sparse,
    },
    Case {
        id: "selector-dense",
        workload: Workload::Selector,
        storage: Storage::Dense,
    },
    Case {
        id: "selector-sparse",
        workload: Workload::Selector,
        storage: Storage::Sparse,
    },
];

struct Arguments {
    case: &'static Case,
    iterations: usize,
}

/// Reject every invalid invocation before symbol registration or timing.
fn arguments() -> Result<Option<Arguments>, String> {
    let arguments: Vec<String> = env::args_os()
        .skip(1)
        .map(|arg| {
            arg.into_string()
                .map_err(|_| "arguments must be valid UTF-8".to_owned())
        })
        .collect::<Result<_, _>>()?;
    if arguments.len() == 1 && arguments[0] == "--version" {
        return Ok(None);
    }
    let [case, iterations] = arguments.as_slice() else {
        return Err("usage: spenso-contraction CASE ITERATIONS | --version".into());
    };
    let case = CASES
        .iter()
        .find(|candidate| candidate.id == case)
        .ok_or_else(|| {
            let known: Vec<_> = CASES.iter().map(|case| case.id).collect();
            format!("unknown case {case}; expected one of {known:?}")
        })?;
    let iterations: usize = iterations
        .parse()
        .map_err(|_| format!("ITERATIONS must be a positive integer, not {iterations}"))?;
    if iterations == 0 || iterations > MAX_ITERATIONS {
        return Err(format!("ITERATIONS must lie in 1..={MAX_ITERATIONS}"));
    }
    Ok(Some(Arguments { case, iterations }))
}

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|byte| format!("{byte:02x}")).collect()
}

fn euclidean(dim: usize, label: usize) -> Slot {
    Euclidean {}
        .new_slot::<AbstractIndex, _, _>(dim, label)
        .to_lib()
}

/// Spenso's canonical ordered structure of `slots`; component data are
/// supplied in its flat order.
fn structure(slots: &[Slot]) -> OrderedStructure {
    OrderedStructure::new(slots.to_vec()).into_canonical()
}

fn dense_tensor(slots: &[Slot], component: impl Fn(usize) -> Atom) -> Result<Tensor, String> {
    let structure = structure(slots);
    let size = structure
        .size()
        .map_err(|error| format!("structure size: {error}"))?;
    let data = (0..size).map(component).collect();
    Ok(DataTensor::Dense(DenseTensor { data, structure }))
}

/// Keeps every component of a dense tensor, or only those with
/// `flat % 4 == 0` in sparse storage.
fn stored(tensor: Tensor, storage: Storage) -> Result<Tensor, String> {
    match (storage, tensor) {
        (Storage::Dense, tensor) => Ok(tensor),
        (Storage::Sparse, DataTensor::Dense(dense)) => Ok(DataTensor::Sparse(dense.to_sparse())),
        (Storage::Sparse, DataTensor::Sparse(_)) => Err("operand is already sparse".into()),
    }
}

fn x() -> Atom {
    Atom::var(symbol!(&format!("{NAMESPACE}::x")))
}

fn y() -> Atom {
    Atom::var(symbol!(&format!("{NAMESPACE}::y")))
}

/// `(x + grouped_single_bench(seed, flat)) * (y + flat)`.
fn grouped_component(seed: usize, flat: usize) -> Atom {
    let tag = function!(
        symbol!(&format!("{NAMESPACE}::grouped_single_bench")),
        Atom::num(seed as i64),
        Atom::num(flat as i64)
    );
    (x() + tag) * (y() + Atom::num(flat as i64))
}

/// `(x + selector_bench(flat)) * (y + flat)`.
fn selector_component(flat: usize) -> Atom {
    let tag = function!(
        symbol!(&format!("{NAMESPACE}::selector_bench")),
        Atom::num(flat as i64)
    );
    (x() + tag) * (y() + Atom::num(flat as i64))
}

/// Component of the right operand, zero off the sparse pattern.
fn sparse_pattern(storage: Storage, flat: usize, value: impl FnOnce() -> Atom) -> Atom {
    if storage == Storage::Sparse && flat % 4 != 0 {
        Atom::Zero
    } else {
        value()
    }
}

/// Dimension of the signed permutation.
const SELECTOR_DIM: usize = 32;

/// The dense `[32, 32]` signed permutation whose entry at contracted
/// coordinate `c` and free coordinate `(5c + 3) mod 32` is `-1` when
/// `c mod 3 == 0` and `+1` otherwise; every other entry is a stored zero.
fn selector(contracted: Slot, free: Slot) -> Result<Tensor, String> {
    let structure = structure(&[contracted, free]);
    let contracted_first = structure.external_structure()[0] == contracted;
    let mut data = vec![Atom::Zero; SELECTOR_DIM * SELECTOR_DIM];
    for coordinate in 0..SELECTOR_DIM {
        let image = (coordinate * 5 + 3) % SELECTOR_DIM;
        let flat = if contracted_first {
            coordinate * SELECTOR_DIM + image
        } else {
            image * SELECTOR_DIM + coordinate
        };
        data[flat] = Atom::num(if coordinate % 3 == 0 { -1 } else { 1 });
    }
    Ok(DataTensor::Dense(DenseTensor { data, structure }))
}

/// The two composite operands of a case, contracted as `left.contract(&right)`.
fn operands(case: &Case) -> Result<(ParamTensor, ParamTensor), String> {
    let storage = case.storage;
    let (left, right) = match case.workload {
        Workload::GroupedSingle => (
            dense_tensor(&[euclidean(6, 0), euclidean(2048, 5)], |flat| {
                grouped_component(0, flat)
            })?,
            dense_tensor(&[euclidean(2048, 5), euclidean(7, 9)], |flat| {
                sparse_pattern(storage, flat, || grouped_component(1, flat))
            })?,
        ),
        Workload::GroupedInterleaved => (
            dense_tensor(
                &[euclidean(4, 0), euclidean(4, 9), euclidean(1024, 5)],
                |flat| grouped_component(0, flat),
            )?,
            dense_tensor(&[euclidean(4, 7), euclidean(1024, 5)], |flat| {
                sparse_pattern(storage, flat, || grouped_component(1, flat))
            })?,
        ),
        Workload::Selector => (
            selector(euclidean(SELECTOR_DIM, 5), euclidean(SELECTOR_DIM, 30))?,
            dense_tensor(
                &[euclidean(SELECTOR_DIM, 5), euclidean(8, 7), euclidean(8, 9)],
                |flat| sparse_pattern(storage, flat, || selector_component(flat)),
            )?,
        ),
    };
    Ok((
        ParamTensor::composite(left),
        ParamTensor::composite(stored(right, storage)?),
    ))
}

fn storage_name(tensor: &Tensor) -> &'static str {
    match tensor {
        DataTensor::Dense(_) => "dense",
        DataTensor::Sparse(_) => "sparse",
    }
}

/// Namespace-qualified, symbol-order-independent identity of each ordered
/// slot: Symbolica's canonical string of the slot atom `rep(dim, index)`.
fn slot_identities(tensor: &Tensor) -> Vec<String> {
    tensor
        .structure()
        .external_structure_iter()
        .map(|slot| slot.to_atom().to_canonical_string())
        .collect()
}

fn terms(expression: &Atom) -> usize {
    match expression.as_view() {
        AtomView::Add(sum) => sum.get_nargs(),
        _ if expression.is_zero() => 0,
        _ => 1,
    }
}

/// Every component in flat-index order, absent sparse entries as the zero.
fn components(tensor: &Tensor) -> Result<Vec<&Atom>, String> {
    let size = tensor
        .structure()
        .size()
        .map_err(|error| format!("structure size: {error}"))?;
    match tensor {
        DataTensor::Dense(dense) => {
            if dense.data.len() != size {
                return Err(format!(
                    "dense storage holds {} components, structure {size}",
                    dense.data.len()
                ));
            }
            Ok(dense.data.iter().collect())
        }
        DataTensor::Sparse(sparse) => {
            if !sparse.zero.is_zero() {
                return Err("sparse storage with a nonzero default".into());
            }
            if let Some(key) = sparse.elements.keys().find(|key| usize::from(**key) >= size) {
                return Err(format!("sparse key {key} outside {size} components"));
            }
            Ok((0..size)
                .map(|flat| {
                    sparse
                        .elements
                        .get(&FlatIndex::from(flat))
                        .unwrap_or(&sparse.zero)
                })
                .collect())
        }
    }
}

/// Exact identity of a tensor's values. `canonical_sha256` digests, in
/// flat-index order, `flat<TAB>canonical<LF>` with the canonical string of the
/// fully expanded component, so it does not depend on how a revision groups
/// or factors equal sums; `form_sha256` digests the unexpanded components.
struct Witness {
    storage: &'static str,
    slots: Vec<String>,
    components: usize,
    stored: usize,
    nonzero: usize,
    canonical_terms: usize,
    canonical_sha256: String,
    form_sha256: String,
}

impl Witness {
    fn of(tensor: &Tensor, expanded: bool) -> Result<Self, String> {
        let components = components(tensor)?;
        let mut form = Sha256::new();
        let mut canonical = Sha256::new();
        let mut canonical_terms = 0;
        let mut nonzero = 0;
        for (flat, component) in components.iter().enumerate() {
            if !component.is_zero() {
                nonzero += 1;
            }
            form.update(format!("{flat}\t{}\n", component.to_canonical_string()).as_bytes());
            if expanded {
                let expansion = component.expand();
                canonical_terms += terms(&expansion);
                canonical
                    .update(format!("{flat}\t{}\n", expansion.to_canonical_string()).as_bytes());
            }
        }
        Ok(Self {
            storage: storage_name(tensor),
            slots: slot_identities(tensor),
            components: components.len(),
            stored: match tensor {
                DataTensor::Dense(dense) => dense.data.len(),
                DataTensor::Sparse(sparse) => sparse.elements.len(),
            },
            nonzero,
            canonical_terms,
            canonical_sha256: if expanded {
                hex(&canonical.finalize())
            } else {
                String::new()
            },
            form_sha256: hex(&form.finalize()),
        })
    }

    fn agrees(&self, other: &Self) -> bool {
        self.storage == other.storage
            && self.slots == other.slots
            && self.components == other.components
            && self.nonzero == other.nonzero
            && self.canonical_terms == other.canonical_terms
            && self.canonical_sha256 == other.canonical_sha256
    }
}

fn contract(left: &ParamTensor, right: &ParamTensor) -> Result<ParamTensor, String> {
    left.contract(right)
        .map_err(|error| format!("contract: {error}"))
}

fn run(arguments: Arguments) -> Result<(), String> {
    let Arguments { case, iterations } = arguments;
    representation::initialize();
    set_symbolica_rayon_enabled(SymbolicParallelism::Serial);
    let (left, right) = operands(case)?;
    let left_witness = Witness::of(&left.tensor, false)?;
    let right_witness = Witness::of(&right.tensor, false)?;
    let mut input = Sha256::new();
    for witness in [&left_witness, &right_witness] {
        input.update(format!("{}\n", witness.storage).as_bytes());
        for slot in &witness.slots {
            input.update(format!("{slot}\n").as_bytes());
        }
        input.update(witness.form_sha256.as_bytes());
        input.update(b"\n");
    }

    // Untimed reference contraction, before the timed ones.
    let reference = contract(&left, &right)?;
    if !matches!(reference.param_type, ParamOrComposite::Composite) {
        return Err("the contraction of composite tensors is not composite".into());
    }
    let witness = Witness::of(&reference.tensor, true)?;

    let mut canonical_fallbacks = 0usize;
    let mut total = Duration::ZERO;
    for iteration in 0..iterations {
        let start = Instant::now();
        let output = contract(black_box(&left), black_box(&right))?;
        let finished = Instant::now();
        let output = black_box(output);
        total += finished - start;
        // Validation and destruction stay outside the clock.
        if !matches!(output.param_type, ParamOrComposite::Composite) {
            return Err(format!("timed iteration {iteration} is not composite"));
        }
        if output.tensor != reference.tensor {
            canonical_fallbacks += 1;
            if !Witness::of(&output.tensor, true)?.agrees(&witness) {
                return Err(format!(
                    "timed iteration {iteration} differs from the reference witness"
                ));
            }
        }
        drop(output);
    }

    let mean = |total: Duration| (total.as_nanos() / iterations as u128) as u64;
    let result = json!({
        "case": case.id,
        "workload": case.workload.name(),
        "right_storage_pattern": match case.storage {
            Storage::Dense => "dense",
            Storage::Sparse => "sparse-flat-mod-4",
        },
        "iterations": iterations,
        "parallelism": "serial",
        "input_sha256": hex(&input.finalize()),
        "left_storage": left_witness.storage,
        "left_slots": left_witness.slots,
        "left_nonzero": left_witness.nonzero,
        "right_storage": right_witness.storage,
        "right_slots": right_witness.slots,
        "right_nonzero": right_witness.nonzero,
        "output_storage": witness.storage,
        "output_slots": witness.slots,
        "output_components": witness.components,
        "output_stored": witness.stored,
        "output_nonzero": witness.nonzero,
        "canonical_terms": witness.canonical_terms,
        "canonical_sha256": witness.canonical_sha256,
        "form_sha256": witness.form_sha256,
        "canonical_fallbacks": canonical_fallbacks,
        "validated_output": true,
        "compute_ns": mean(total),
    });
    println!("RESULT {result}");
    Ok(())
}

fn main() -> ExitCode {
    match arguments() {
        Ok(None) => {
            println!("{VERSION}");
            ExitCode::SUCCESS
        }
        Ok(Some(arguments)) => match run(arguments) {
            Ok(()) => ExitCode::SUCCESS,
            Err(error) => {
                eprintln!("error: {error}");
                ExitCode::FAILURE
            }
        },
        Err(error) => {
            eprintln!("error: {error}");
            ExitCode::from(2)
        }
    }
}
