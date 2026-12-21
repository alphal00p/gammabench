//! Gammabench driver: Idenso tensor reductions of frozen GammaLoop workflow inputs.
//!
//! Usage: `idenso-tensor-reduction CASE FIXTURE ITERATIONS` or `--version`.
//!
//! Every argument, the fixture's SHA-256 and its parse are checked before any
//! clock starts. One untimed reference reduction supplies the canonical
//! output. Each of the ITERATIONS timed reductions admits a fresh copy of the
//! parsed atom with `SymbolicTensor::infer` and applies the case's Idenso
//! operation. The reference reduction runs before the timed reductions, except
//! for a cold case, whose timed reductions run first so that the first one meets
//! a process in which no Idenso reduction has run (no process-wide memo is
//! warm). Outside the clock every timed output must be identical to the
//! reference output (expression and ordered slots); an output that is not is
//! canonized (after full expansion for the BMHV cases) and must equal the
//! reference canonical form exactly. `RESULT` carries the mean clock values
//! and the canonical witness. Every operation keeps the ordered interface,
//! except the BMHV physical projection, whose native four-dimensional output
//! interface is part of its witness.
//!
//! The driver uses only public Idenso APIs that GammaLoop `main`, PR #457,
//! PR #452 and PR #456 share, so one driver and one Cargo lock build every
//! revision.

use std::env;
use std::fs;
use std::hint::black_box;
use std::process::ExitCode;
use std::sync::OnceLock;
use std::time::{Duration, Instant};

use idenso::color::ColorSimplifySettings;
use idenso::dirac::{BmhvSpaces, GammaScheme, GammaSimplifySettings};
use idenso::representations;
use idenso::tensor::{AlgebraSettings, ContractSettings, ReductionStatus, SymbolicTensor};
use serde_json::json;
use sha2::{Digest, Sha256};
use spenso::network::tags::SPENSO_TAG;
use spenso::structure::partial::{
    PartialIndex, PartialSlot, PartialStructure, PartialStructureExt,
};
use spenso::structure::slot::IsAbstractSlot;
use symbolica::atom::{Atom, AtomCore, AtomView};
use symbolica::parser::ParseSettings;
use symbolica::symbol;

type Tensor = SymbolicTensor<PartialStructure>;

const VERSION: &str = "gammabench-idenso-tensor-reduction driver 3";
/// Local namespace replacing the workflow namespaces of the saved inputs, as
/// in Idenso's own `dummy_collection` example and chain precheck tests.
const NAMESPACE: &str = "idenso_tensor_reduction";
const MAX_ITERATIONS: usize = 100_000;

/// A frozen GammaLoop workflow input and its SHA-256.
struct Fixture {
    file: &'static str,
    sha256: &'static str,
}

const GL16: Fixture = Fixture {
    file: "aa_aa_2l_gl16_integrated_uv_start_after_simplify_metrics.sym",
    sha256: "1466fa00bf69c90b3261e16f58bd62fa78b2ac2c653b9437835d4300e93fd5f3",
};
const GL16_ODD_TRACE: Fixture = Fixture {
    file: "aa_aa_2l_gl16_odd_trace_term.sym",
    sha256: "d0db81f5a3cd632034fc3bf9c275dbd396ff16998d5f0e0cd863b2dcb180d894",
};
const D11_CHAIN: Fixture = Fixture {
    file: "d11_contracted_temporal_chain.sym",
    sha256: "0121848d8da6f27593677afb4c46ec10192637d2d3cb82bad110690dd5d00c60",
};
const FK0032: Fixture = Fixture {
    file: "fk0032-projected.expr",
    sha256: "dabfc5a6acf62654433ec7c5651a710f760ff01706cf782260464dc1f3dd8e00",
};
const LADDER: Fixture = Fixture {
    file: "massive-fermion-ladder.expr",
    sha256: "71b901a8b7a14ab411085c96e1dac850a9033c5d7958594d71fbb466c267ef2f",
};
/// Synthetic BMHV numerator of separate explicit-spinor Dirac matrices
/// (`fixtures/generate_bmhv_separate_words.py`).
const BMHV_WORDS: Fixture = Fixture {
    file: "bmhv-separate-dirac-words.expr",
    sha256: "e1662498c95e7e682d729cd3c1a10fcfdffd512f5756f83a33691f5acac2d4d7",
};

/// Synthetic BMHV sum of 200 settled summands and five active multi-pass
/// products (`fixtures/generate_bmhv_settled_summands.py simplify`).
const BMHV_SETTLED_SIMPLIFY: Fixture = Fixture {
    file: "bmhv-settled-simplify.expr",
    sha256: "87c2650a0d59ba98fe262475c6523fd65ac1c9e8f7905672cb2189594e435fb5",
};
/// Synthetic BMHV sum of 320 settled summands and four active multi-pass
/// products (`fixtures/generate_bmhv_settled_summands.py projection`).
const BMHV_SETTLED_PROJECTION: Fixture = Fixture {
    file: "bmhv-settled-projection.expr",
    sha256: "9d164fff0bb6e2009d622d5422c3263415f7d07750c4a69f24076ad895998b14",
};

/// The BMHV dimension symbols `d` and `dh` of the synthetic fixtures.
const BMHV_FULL: &str = "idenso_tensor_reduction::d";
const BMHV_HAT: &str = "idenso_tensor_reduction::dh";
/// Built with the symbols, before any clock.
static BMHV_SPACES: OnceLock<BmhvSpaces> = OnceLock::new();

#[derive(Clone, Copy)]
enum Operation {
    /// `contract(ContractSettings::default())`.
    Contract,
    /// `simplify_algebra` with default Dirac settings only.
    Gamma,
    /// `simplify_algebra` with default colour settings only.
    Color,
    /// `simplify_algebra` with default Dirac settings in the BMHV scheme
    /// (`GammaScheme::Bmhv`) only.
    BmhvGamma,
    /// `simplify_algebra` with default Dirac settings in the BMHV scheme and
    /// epsilon simplification, which must report `ReductionStatus::Complete`.
    BmhvGammaEpsilon,
    /// `BmhvSpaces::physical_projection`, which maps the full and barred
    /// interface slots to the native `mink(4)`.
    BmhvPhysicalProjection,
    /// `canonize()`.
    Canonize,
}

impl Operation {
    fn name(self) -> &'static str {
        match self {
            Self::Contract => "contract",
            Self::Gamma => "simplify-algebra-gamma",
            Self::Color => "simplify-algebra-color",
            Self::BmhvGamma => "simplify-algebra-gamma-bmhv",
            Self::BmhvGammaEpsilon => "simplify-algebra-gamma-bmhv-epsilon",
            Self::BmhvPhysicalProjection => "bmhv-physical-projection",
            Self::Canonize => "canonize",
        }
    }

    /// Whether the witness canonizes the expanded output. The BMHV reduction
    /// may group equal scalar coefficients differently between revisions
    /// (`dh*(2*A-2*B)-4*A+4*B` versus `(2*dh-4)*A+(4-2*dh)*B`).
    fn expanded_witness(self) -> bool {
        matches!(
            self,
            Self::BmhvGamma | Self::BmhvGammaEpsilon | Self::BmhvPhysicalProjection
        )
    }

    /// Whether the output keeps the input's ordered interface. The physical
    /// projection replaces each full or barred interface slot by its native
    /// four-dimensional slot; its output interface is part of the witness.
    fn preserves_interface(self) -> bool {
        !matches!(self, Self::BmhvPhysicalProjection)
    }

    fn bmhv_spaces() -> Result<BmhvSpaces, String> {
        BMHV_SPACES
            .get()
            .copied()
            .ok_or_else(|| "the BMHV spaces are built with the symbols".into())
    }

    fn apply(self, tensor: &Tensor) -> Result<Tensor, String> {
        let algebra = |settings: AlgebraSettings| {
            tensor
                .simplify_algebra(&settings)
                .map_err(|error| format!("simplify_algebra: {error}"))
        };
        match self {
            Self::Contract => tensor
                .contract(ContractSettings::default())
                .map_err(|error| format!("contract: {error}")),
            Self::Gamma => algebra(AlgebraSettings {
                gamma: Some(GammaSimplifySettings::default()),
                ..Default::default()
            }),
            Self::Color => algebra(AlgebraSettings {
                color: Some(ColorSimplifySettings::default()),
                ..Default::default()
            }),
            Self::BmhvGamma => {
                let spaces = *BMHV_SPACES
                    .get()
                    .ok_or("the BMHV spaces are built with the symbols")?;
                algebra(AlgebraSettings {
                    gamma: Some(
                        GammaSimplifySettings::default().with_scheme(GammaScheme::Bmhv(spaces)),
                    ),
                    ..Default::default()
                })
            }
            Self::BmhvGammaEpsilon => {
                let spaces = Self::bmhv_spaces()?;
                let reduced = algebra(AlgebraSettings {
                    gamma: Some(
                        GammaSimplifySettings::default().with_scheme(GammaScheme::Bmhv(spaces)),
                    ),
                    epsilon: true,
                    ..Default::default()
                })?;
                if reduced.reduction_status() != ReductionStatus::Complete {
                    return Err("BMHV simplification did not reach a fixed point".into());
                }
                Ok(reduced)
            }
            Self::BmhvPhysicalProjection => Self::bmhv_spaces()?
                .physical_projection(tensor)
                .map_err(|error| format!("physical_projection: {error}")),
            Self::Canonize => tensor
                .canonize()
                .map_err(|error| format!("canonize: {error}")),
        }
    }
}

/// When the untimed reference reduction runs relative to the timed ones.
#[derive(Clone, Copy, PartialEq, Eq)]
enum Reference {
    /// Before the timed reductions (every timed reduction follows it).
    First,
    /// After the timed reductions, so the first timed reduction is the first
    /// Idenso reduction of the process (cold process-wide state).
    Last,
}

impl Reference {
    fn name(self) -> &'static str {
        match self {
            Self::First => "before-timed",
            Self::Last => "after-timed",
        }
    }
}

struct Case {
    id: &'static str,
    fixture: Fixture,
    operation: Operation,
    reference: Reference,
}

const CASES: &[Case] = &[
    Case {
        id: "gl16-contract",
        fixture: GL16,
        operation: Operation::Contract,
        reference: Reference::First,
    },
    Case {
        id: "gl16-gamma",
        fixture: GL16,
        operation: Operation::Gamma,
        reference: Reference::First,
    },
    Case {
        id: "gl16-canonize",
        fixture: GL16,
        operation: Operation::Canonize,
        reference: Reference::First,
    },
    Case {
        id: "gl16-odd-trace-gamma",
        fixture: GL16_ODD_TRACE,
        operation: Operation::Gamma,
        reference: Reference::First,
    },
    Case {
        id: "d11-chain-gamma",
        fixture: D11_CHAIN,
        operation: Operation::Gamma,
        reference: Reference::First,
    },
    Case {
        id: "fk0032-color",
        fixture: FK0032,
        operation: Operation::Color,
        reference: Reference::First,
    },
    Case {
        id: "fk0032-contract",
        fixture: FK0032,
        operation: Operation::Contract,
        reference: Reference::First,
    },
    Case {
        id: "ladder-contract",
        fixture: LADDER,
        operation: Operation::Contract,
        reference: Reference::First,
    },
    Case {
        id: "ladder-canonize",
        fixture: LADDER,
        operation: Operation::Canonize,
        reference: Reference::First,
    },
    Case {
        id: "bmhv-words-gamma",
        fixture: BMHV_WORDS,
        operation: Operation::BmhvGamma,
        reference: Reference::Last,
    },
    Case {
        id: "bmhv-words-gamma-warm",
        fixture: BMHV_WORDS,
        operation: Operation::BmhvGamma,
        reference: Reference::First,
    },
    Case {
        id: "bmhv-settled-simplify",
        fixture: BMHV_SETTLED_SIMPLIFY,
        operation: Operation::BmhvGammaEpsilon,
        reference: Reference::First,
    },
    Case {
        id: "bmhv-settled-projection",
        fixture: BMHV_SETTLED_PROJECTION,
        operation: Operation::BmhvPhysicalProjection,
        reference: Reference::First,
    },
];

struct Arguments {
    case: &'static Case,
    source: String,
    iterations: usize,
}

/// Reject every invalid invocation before symbol registration or timing.
fn arguments() -> Result<Option<Arguments>, String> {
    let arguments: Vec<String> = env::args().skip(1).collect();
    if arguments.len() == 1 && arguments[0] == "--version" {
        return Ok(None);
    }
    let [case, fixture, iterations] = arguments.as_slice() else {
        return Err("usage: idenso-tensor-reduction CASE FIXTURE ITERATIONS | --version".into());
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
    if case.reference == Reference::Last && iterations != 1 {
        return Err(format!(
            "cold case {} requires ITERATIONS=1, not {iterations}",
            case.id
        ));
    }
    let bytes = fs::read(fixture).map_err(|error| format!("reading {fixture}: {error}"))?;
    let digest = hex(&Sha256::digest(&bytes));
    if digest != case.fixture.sha256 {
        return Err(format!(
            "{fixture} has SHA-256 {digest}; case {} requires {} ({})",
            case.id, case.fixture.sha256, case.fixture.file
        ));
    }
    let source = String::from_utf8(bytes).map_err(|_| format!("{fixture} is not UTF-8"))?;
    Ok(Some(Arguments {
        case,
        source,
        iterations,
    }))
}

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|byte| format!("{byte:02x}")).collect()
}

/// Library representations, rank-one momenta, index labels and BMHV spaces
/// of the inputs.
fn register_symbols() -> Result<(), String> {
    representations::initialize();
    for momentum in ["Q", "K", "P"] {
        SPENSO_TAG.rank_one_tensor_symbol(&format!("{NAMESPACE}::{momentum}"));
    }
    for label in ["hedge", "edge", "dummy"] {
        symbol!(
            &format!("{NAMESPACE}::{label}"),
            tags = [SPENSO_TAG.index.clone()]
        );
    }
    let spaces = BmhvSpaces::new(symbol!(BMHV_FULL), symbol!(BMHV_HAT))
        .map_err(|error| format!("BMHV spaces: {error}"))?;
    BMHV_SPACES
        .set(spaces)
        .map_err(|_| "the BMHV spaces are built once".to_string())?;
    // Compact vectors `p0`..`p5` of the settled-summand fixtures, registered
    // last so that every earlier registration keeps its order.
    for vector in 0..6 {
        SPENSO_TAG.rank_one_tensor_symbol(&format!("{NAMESPACE}::p{vector}"));
    }
    Ok(())
}

fn parse(source: &str) -> Result<Atom, String> {
    let source = source
        .replace("gammalooprs::", &format!("{NAMESPACE}::"))
        .replace(
            "subclass_preservation_benchmark::",
            &format!("{NAMESPACE}::"),
        );
    Atom::parse(&source, "spenso", ParseSettings::symbolica())
        .map_err(|error| format!("parsing the fixture: {error}"))
}

fn terms(expression: &Atom) -> usize {
    match expression.as_view() {
        AtomView::Add(sum) => sum.get_nargs(),
        _ if expression.is_zero() => 0,
        _ => 1,
    }
}

/// Namespace-qualified, symbol-order-independent identity of one logical slot:
/// Symbolica's canonical string of the slot atom `rep(dim, index)` (a dual
/// representation wrapped in `dind`), as Spenso serializes an explicit slot, so
/// representation, dimension, orientation and every index namespace are kept.
/// An unresolved occurrence-local port keeps its representation and port id.
fn slot_identity(slot: &PartialSlot) -> String {
    match slot.aind {
        PartialIndex::Explicit(index) => slot
            .rep()
            .to_symbolic([Atom::from(index)])
            .to_canonical_string(),
        PartialIndex::Open(port) => format!(
            "{}#{port}",
            slot.rep().to_symbolic([]).to_canonical_string()
        ),
    }
}

fn slot_identities(slots: &[PartialSlot]) -> Vec<String> {
    slots.iter().map(slot_identity).collect()
}

/// The exact canonical output: Idenso's canonical tensor form, printed in
/// Symbolica's symbol-order-independent canonical string, and its typed
/// ordered slots. An expanded witness canonizes the fully expanded output
/// instead, so it does not depend on how scalar coefficients are grouped.
struct Canonical {
    expression: Atom,
    text: String,
    slots: Vec<PartialSlot>,
}

impl Canonical {
    fn of(tensor: &Tensor, expanded: bool) -> Result<Self, String> {
        let expansion;
        let tensor = if expanded {
            expansion = Tensor::infer(tensor.expression().expand())
                .map_err(|error| format!("infer of the expanded output: {error}"))?;
            if expansion.structure().logical_slots() != tensor.structure().logical_slots() {
                return Err("expansion changed the ordered interface".into());
            }
            &expansion
        } else {
            tensor
        };
        let canonical = tensor
            .canonize()
            .map_err(|error| format!("canonize: {error}"))?;
        Ok(Self {
            text: canonical.expression().to_canonical_string(),
            slots: canonical.structure().logical_slots(),
            expression: canonical.expression().clone(),
        })
    }

    fn agrees(&self, other: &Self) -> bool {
        self.expression == other.expression && self.text == other.text && self.slots == other.slots
    }
}

/// The untimed reference reduction and the canonical witness of its output.
struct ReferenceReduction {
    input_slots: Vec<String>,
    output: Tensor,
    slots: Vec<PartialSlot>,
    output_terms: usize,
    canonical: Canonical,
}

impl ReferenceReduction {
    fn of(case: &Case, input: &Atom) -> Result<Self, String> {
        let admitted = Tensor::infer(input.clone()).map_err(|error| format!("infer: {error}"))?;
        let input_slots = slot_identities(&admitted.structure().logical_slots());
        let output = case.operation.apply(&admitted)?;
        if case.operation.preserves_interface()
            && output.structure().logical_slots() != admitted.structure().logical_slots()
        {
            return Err(format!(
                "{} changed the ordered interface",
                case.operation.name()
            ));
        }
        Ok(Self {
            input_slots,
            output_terms: terms(output.expression()),
            canonical: Canonical::of(&output, case.operation.expanded_witness())?,
            slots: output.structure().logical_slots(),
            output,
        })
    }

    /// Outside every clock. An output identical to the reference output has
    /// its canonical form; any other output is canonized and compared with the
    /// reference canonical form.
    fn check(
        &self,
        case: &Case,
        iteration: usize,
        output: &Tensor,
        fallbacks: &mut usize,
    ) -> Result<(), String> {
        let identical = output.expression() == self.output.expression()
            && output.structure().logical_slots() == self.slots;
        if !identical {
            *fallbacks += 1;
            if !Canonical::of(output, case.operation.expanded_witness())?.agrees(&self.canonical) {
                return Err(format!(
                    "timed iteration {iteration} differs from the reference canonical output"
                ));
            }
        }
        Ok(())
    }
}

fn run(arguments: Arguments) -> Result<(), String> {
    let Arguments {
        case,
        source,
        iterations,
    } = arguments;
    register_symbols()?;
    let input = parse(&source)?;
    drop(source);

    // Untimed reference reduction, before the timed ones unless the case is cold.
    let early = match case.reference {
        Reference::First => Some(ReferenceReduction::of(case, &input)?),
        Reference::Last => None,
    };

    let mut canonical_fallbacks = 0usize;
    // Timed outputs of a cold case wait, untimed, for the reference output.
    let mut pending = Vec::new();

    let mut admit = Duration::ZERO;
    let mut reduce = Duration::ZERO;
    for iteration in 0..iterations {
        let atom = input.clone();
        let start = Instant::now();
        let tensor = Tensor::infer(black_box(atom)).map_err(|error| format!("infer: {error}"))?;
        let admitted_at = Instant::now();
        let output = case.operation.apply(black_box(&tensor))?;
        let finished = Instant::now();
        let output = black_box(output);
        admit += admitted_at - start;
        reduce += finished - admitted_at;
        // Validation and destruction stay outside the clock.
        match &early {
            Some(reference) => {
                reference.check(case, iteration, &output, &mut canonical_fallbacks)?;
                drop((tensor, output));
            }
            None => {
                drop(tensor);
                pending.push(output);
            }
        }
    }
    let reference = match early {
        Some(reference) => reference,
        None => ReferenceReduction::of(case, &input)?,
    };
    for (iteration, output) in pending.into_iter().enumerate() {
        reference.check(case, iteration, &output, &mut canonical_fallbacks)?;
    }
    let ReferenceReduction {
        input_slots,
        output: reference_output,
        output_terms,
        canonical: reference,
        ..
    } = reference;
    drop(reference_output);

    let mean = |total: Duration| (total.as_nanos() / iterations as u128) as u64;
    let result = json!({
        "case": case.id,
        "operation": case.operation.name(),
        "reference_reduction": case.reference.name(),
        "witness": if case.operation.expanded_witness() { "canonize-expanded" } else { "canonize" },
        "fixture": case.fixture.file,
        "fixture_sha256": case.fixture.sha256,
        "iterations": iterations,
        "input_terms": terms(&input),
        "input_slots": input_slots,
        "output_terms": output_terms,
        "canonical_fallbacks": canonical_fallbacks,
        "canonical_terms": terms(&reference.expression),
        "canonical_slots": slot_identities(&reference.slots),
        "canonical_sha256": hex(&Sha256::digest(reference.text.as_bytes())),
        "validated_output": true,
        "compute_ns": mean(admit + reduce),
        "admit_ns": mean(admit),
        "reduce_ns": mean(reduce),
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
