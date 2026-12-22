//! Gammabench driver: GammaLoop UV power counting (`compute_dod`) over frozen
//! three-loop graph sets.
//!
//! Usage: `uv-power-counting CASE FIXTURE` or `--version`.
//!
//! Outside the clock the driver checks its arguments and the fixture's
//! SHA-256, initialises GammaLoop, loads the case's built-in model, parses
//! every graph of the fixture and enumerates the case's target subgraphs:
//! either the candidate spinneys (`UltravioletGraph::spinneys`, every union of
//! cycles with `local_dod >= 0`, as `classified_spinneys` sees them) or every
//! cycle union (`UltravioletGraph::all_cycle_unions`, as `uv::profile` sees
//! them), both on the graph's non-dummy domain and without the empty subgraph.
//! Targets are sorted by (graph index, graph name, subgraph label).
//!
//! The single clock `compute_dod_ns` covers one `compute_dod` call per target,
//! in that order, retaining every degree. Outside the clock the degrees become
//! exact witnesses: counts, sum, extrema and the SHA-256 of the canonical
//! `graph_name\tsubgraph_label\tdod\n` listing.
//!
//! The driver uses only public `gammalooprs` APIs shared by GammaLoop `main`
//! (ec5210a53ada) and PR #428 (f97e64ca027c), so one driver and one Cargo lock
//! build both revisions.

use std::env;
use std::fs;
use std::hint::black_box;
use std::process::ExitCode;
use std::time::Instant;

use gammalooprs::graph::{FeynmanGraph, Graph};
use gammalooprs::model::{Model, ModelGammaLoopExt};
use gammalooprs::utils::load_generic_model;
use gammalooprs::uv::UltravioletGraph;
use linnet::half_edge::subgraph::{SuBitGraph, SubSetLike};
use serde_json::json;
use sha2::{Digest, Sha256};

const VERSION: &str = "gammabench-uv-power-counting driver 1";

/// A frozen GammaLoop graph file, its SHA-256 and its graph inventory.
struct Fixture {
    file: &'static str,
    sha256: &'static str,
    graphs: usize,
}

const RQFT_GHG_3L: Fixture = Fixture {
    file: "rqft_ghG_3l.dot",
    sha256: "fd3a6ccef3e69562b73c045c42ef3a4b4393c9d19be40edc5793ab3adfef8f53",
    graphs: 78,
};
const RQFT_A_3L: Fixture = Fixture {
    file: "rqft_a_3l_no_ghost.dot",
    sha256: "34095b814b5b56dbf85ad3e4f1f3754211a671b95032ed6bd57c8c3f4658c6ae",
    graphs: 27,
};
const SCALAR_3L_CORPUS: Fixture = Fixture {
    file: "scalar_3l_corpus.dot",
    sha256: "1f1167a3fe87fe26db9284692a7f198ca185a6434f7690145e6d08cb1ea43383",
    graphs: 3,
};

/// The GammaLoop built-in model of a case, as GammaLoop's own tests load it.
#[derive(Clone, Copy)]
enum ModelChoice {
    /// `load_generic_model("sm")`.
    Sm,
    /// `load_generic_model("sm")` simplified with a massless down quark
    /// (`MD = 0`), as GammaLoop's `finite_part_photon_3loop_no_ghost` test.
    SmMasslessDown,
    /// `load_generic_model("scalars")`.
    Scalars,
}

impl ModelChoice {
    fn name(self) -> &'static str {
        match self {
            Self::Sm => "sm",
            Self::SmMasslessDown => "sm (MD = 0)",
            Self::Scalars => "scalars",
        }
    }

    fn load(self) -> Result<Model, String> {
        match self {
            Self::Sm => Ok(load_generic_model("sm")),
            Self::Scalars => Ok(load_generic_model("scalars")),
            Self::SmMasslessDown => {
                let mut model = load_generic_model("sm");
                let mut parameters = model.default_param_card();
                if parameters.insert("MD".into(), Default::default()).is_none() {
                    return Err("the sm parameter card has no MD entry".into());
                }
                model
                    .simplify(&mut parameters)
                    .map_err(|error| format!("simplifying the sm model with MD = 0: {error}"))?;
                if !model.particle_is_massless(model.get_particle("d")) {
                    return Err("the d quark is massive after setting MD = 0".into());
                }
                Ok(model)
            }
        }
    }
}

/// Which subgraphs of each graph receive one `compute_dod` call.
#[derive(Clone, Copy)]
enum Targets {
    /// Nonempty `spinneys(&no_dummy())`: unions of cycles with
    /// `local_dod >= 0`, the candidates `classified_spinneys` classifies.
    Spinneys,
    /// Nonempty `all_cycle_unions(&no_dummy())`: every union of cycles, the
    /// inventory `uv::profile` power-counts.
    CycleUnions,
}

impl Targets {
    fn name(self) -> &'static str {
        match self {
            Self::Spinneys => "spinneys",
            Self::CycleUnions => "all-cycle-unions",
        }
    }

    fn of(self, graph: &Graph) -> Vec<SuBitGraph> {
        let domain = graph.no_dummy();
        let subgraphs = match self {
            Self::Spinneys => graph.spinneys(&domain),
            Self::CycleUnions => graph.all_cycle_unions(&domain),
        };
        subgraphs
            .into_iter()
            .map(|subgraph| subgraph.filter)
            .filter(|filter| !filter.is_empty())
            .collect()
    }
}

struct Case {
    id: &'static str,
    fixture: Fixture,
    model: ModelChoice,
    targets: Targets,
}

const CASES: &[Case] = &[
    Case {
        id: "rqft-ghg-3l-spinneys",
        fixture: RQFT_GHG_3L,
        model: ModelChoice::Sm,
        targets: Targets::Spinneys,
    },
    Case {
        id: "rqft-ghg-3l-cycles",
        fixture: RQFT_GHG_3L,
        model: ModelChoice::Sm,
        targets: Targets::CycleUnions,
    },
    Case {
        id: "rqft-a-3l-cycles",
        fixture: RQFT_A_3L,
        model: ModelChoice::SmMasslessDown,
        targets: Targets::CycleUnions,
    },
    Case {
        id: "scalar-3l-corpus-cycles",
        fixture: SCALAR_3L_CORPUS,
        model: ModelChoice::Scalars,
        targets: Targets::CycleUnions,
    },
];

struct Arguments {
    case: &'static Case,
    source: String,
}

/// Reject every invalid invocation before GammaLoop initialisation or timing.
fn arguments() -> Result<Option<Arguments>, String> {
    let arguments: Vec<String> = env::args().skip(1).collect();
    if arguments.len() == 1 && arguments[0] == "--version" {
        return Ok(None);
    }
    let [case, fixture] = arguments.as_slice() else {
        return Err("usage: uv-power-counting CASE FIXTURE | --version".into());
    };
    let case = CASES
        .iter()
        .find(|candidate| candidate.id == case)
        .ok_or_else(|| {
            let known: Vec<_> = CASES.iter().map(|case| case.id).collect();
            format!("unknown case {case}; expected one of {known:?}")
        })?;
    let bytes = fs::read(fixture).map_err(|error| format!("reading {fixture}: {error}"))?;
    let digest = hex(&Sha256::digest(&bytes));
    if digest != case.fixture.sha256 {
        return Err(format!(
            "{fixture} has SHA-256 {digest}; case {} requires {} ({})",
            case.id, case.fixture.sha256, case.fixture.file
        ));
    }
    let source = String::from_utf8(bytes).map_err(|_| format!("{fixture} is not UTF-8"))?;
    Ok(Some(Arguments { case, source }))
}

fn hex(bytes: &[u8]) -> String {
    bytes.iter().map(|byte| format!("{byte:02x}")).collect()
}

/// One prepared `compute_dod` evaluation.
struct Target {
    graph: usize,
    label: String,
    subgraph: SuBitGraph,
}

fn run(arguments: Arguments) -> Result<(), String> {
    let Arguments { case, source } = arguments;
    gammalooprs::initialisation::initialise()
        .map_err(|error| format!("initialising GammaLoop: {error}"))?;
    let model = case.model.load()?;
    let graphs: Vec<Graph> =
        Graph::from_dot(&source, &model).map_err(|error| format!("parsing graphs: {error}"))?;
    drop(source);
    if graphs.len() != case.fixture.graphs {
        return Err(format!(
            "{} holds {} graphs; expected {}",
            case.fixture.file,
            graphs.len(),
            case.fixture.graphs
        ));
    }

    // Untimed enumeration in a deterministic order.
    let mut targets: Vec<Target> = graphs
        .iter()
        .enumerate()
        .flat_map(|(index, graph)| {
            case.targets.of(graph).into_iter().map(move |subgraph| Target {
                graph: index,
                label: subgraph.string_label(),
                subgraph,
            })
        })
        .collect();
    targets.sort_by(|left, right| {
        (left.graph, &graphs[left.graph].name, &left.label).cmp(&(
            right.graph,
            &graphs[right.graph].name,
            &right.label,
        ))
    });
    if targets.windows(2).any(|pair| {
        pair[0].graph == pair[1].graph && pair[0].label == pair[1].label
    }) {
        return Err("two targets of one graph share a subgraph label".into());
    }
    if targets.is_empty() {
        return Err("the case has no target subgraphs".into());
    }

    // Timed region: one compute_dod per prepared target; degrees retained.
    let mut dods: Vec<i32> = Vec::with_capacity(targets.len());
    let start = Instant::now();
    for target in &targets {
        let graph = black_box(&graphs[target.graph]);
        dods.push(graph.compute_dod(black_box(&target.subgraph)));
    }
    let elapsed = start.elapsed();
    let dods = black_box(dods);

    // Exact witnesses, outside the clock.
    let mut listing = Sha256::new();
    for (target, dod) in targets.iter().zip(&dods) {
        listing.update(
            format!("{}\t{}\t{dod}\n", graphs[target.graph].name, target.label).as_bytes(),
        );
    }
    let result = json!({
        "case": case.id,
        "fixture": case.fixture.file,
        "fixture_sha256": case.fixture.sha256,
        "model": case.model.name(),
        "targets": case.targets.name(),
        "graphs": graphs.len(),
        "subgraphs": dods.len(),
        "divergent_count": dods.iter().filter(|dod| **dod >= 0).count(),
        "dod_sum": dods.iter().map(|dod| i64::from(*dod)).sum::<i64>(),
        "dod_min": dods.iter().min(),
        "dod_max": dods.iter().max(),
        "dods_sha256": hex(&listing.finalize()),
        "compute_dod_ns": u64::try_from(elapsed.as_nanos()).map_err(|_| "clock overflow")?,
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
