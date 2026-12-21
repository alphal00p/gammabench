//! Numerator-grouped full-diagram generation through FeynKit's staged public API.
//!
//! The request is built the way `gammaloop generate xs ... --numerator-grouping ...
//! --only-diagrams` builds it: the shared process grammar (`Request::parse`), explicit
//! topology vetoes and cut ranges, then
//! `generate -> route -> select -> numerators -> group`.
//! The completion clock of the grouped contract is the `group` stage; generation and
//! numerator construction are measured separately. Group qualification (the structural
//! inventory of the ungrouped set, dump, provenance checks and factor evaluation) runs only
//! in `grouped-dump` mode and outside the `generation_ns` and `grouping_ns` clocks.

use feynkit_generator::{
    Bridges, BuiltDiagramSet, GenerationType, GraphGroupingOptions, Grouping, Naming,
    NumeratorOptions, Range, Request, Run, Selection, Symmetrize, TopologyRules,
};
use feynkit_graph::{FeynmanDiagram, expressions::evaluate_overall_factor};
use feynkit_model::{ComplexValue, Model};
use serde::Deserialize;
use serde_json::{Value, json};
use std::{
    collections::{BTreeMap, HashMap},
    fs::File,
    io::BufReader,
    sync::Arc,
    time::Instant,
};
use symbolica::{
    atom::{Atom, AtomCore},
    symbol,
};

const CONTRACT: &str = "numerator-grouped-full-diagrams-v1";

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct ModelSpec {
    /// Only FeynKit's embedded complete Standard Model is accepted.
    builtin: String,
    /// Particles whose mass parameters become structural zeros.
    massless_particles: Vec<String>,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct TopologySpec {
    self_loops: bool,
    zero_flow_edges: bool,
    self_energies: String,
    tadpoles: String,
    snails: String,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct CutSpec {
    blobs: [usize; 2],
    spectators: [usize; 2],
    sewn_tadpoles: bool,
    symmetrize_left_right: bool,
}

#[derive(Debug, Deserialize)]
#[serde(deny_unknown_fields)]
struct GroupingSpec {
    mode: String,
    numerical_sample_seed: u16,
    number_of_numerical_samples: usize,
    differentiate_particle_masses_only: bool,
    fully_numerical_substitution: bool,
    check_canonical_numerator: bool,
    symmetric_polarizations: bool,
    identify_equal_denominators: bool,
}

#[derive(Debug, Deserialize)]
struct Case {
    name: String,
    kind: String,
    process: String,
    model: ModelSpec,
    topology: TopologySpec,
    cuts: CutSpec,
    naming_prefix: String,
    grouping: GroupingSpec,
}

fn veto(name: &str) -> feynkit_generator::Veto {
    match name {
        "none" => feynkit_generator::Veto::default(),
        "all" => feynkit_generator::Veto::all(),
        "massive" => feynkit_generator::Veto::massive(),
        "massless" => feynkit_generator::Veto::massless(),
        other => panic!("unknown veto class {other}"),
    }
}

fn model(spec: &ModelSpec) -> Model {
    assert_eq!(spec.builtin, "standard_model", "unsupported builtin model");
    let base = Model::standard_model();
    let particles = spec
        .massless_particles
        .iter()
        .map(|name| base.particle_id(name).expect("known massless particle"))
        .collect::<Vec<_>>();
    base.with_massless_particles(particles)
        .expect("massless restriction must validate")
}

fn request(case: &Case, model: &Model) -> Request {
    assert_eq!(case.kind, "cross_section", "only cross sections are declared");
    let request = Request::parse(model, GenerationType::CrossSection, &case.process, None)
        .expect("process text must parse");
    let topology = TopologyRules {
        bridges: Bridges::Any,
        self_loops: case.topology.self_loops,
        zero_flow_edges: case.topology.zero_flow_edges,
        max_vertices: None,
        self_energies: veto(&case.topology.self_energies),
        tadpoles: veto(&case.topology.tadpoles),
        snails: veto(&case.topology.snails),
        fermion_loops: Range::Unrestricted,
        factorized_loops: Range::Unrestricted,
    };
    let mut cuts = request.cuts().clone();
    cuts.blobs = Range::from(case.cuts.blobs[0]..=case.cuts.blobs[1]);
    cuts.spectators = Range::from(case.cuts.spectators[0]..=case.cuts.spectators[1]);
    cuts.sewn_tadpoles = case.cuts.sewn_tadpoles;
    cuts.symmetrize_left_right = case.cuts.symmetrize_left_right;
    let request = request
        .with_topology(topology)
        .with_cuts(cuts)
        .with_symmetrize(Symmetrize::default());
    request.validate_in(model).expect("request must validate");
    request
}

fn grouping(spec: &GroupingSpec) -> Grouping {
    let options = GraphGroupingOptions {
        numerical_sample_seed: spec.numerical_sample_seed,
        number_of_numerical_samples: spec.number_of_numerical_samples,
        differentiate_particle_masses_only: spec.differentiate_particle_masses_only,
        fully_numerical_substitution: spec.fully_numerical_substitution,
        check_canonical_numerator: spec.check_canonical_numerator,
        symmetric_polarizations: spec.symmetric_polarizations,
        identify_equal_denominators: spec.identify_equal_denominators,
    };
    match spec.mode.as_str() {
        "up_to_scalar" => Grouping::UpToScalar(options),
        "up_to_sign" => Grouping::UpToSign(options),
        "identical" => Grouping::Identical(options),
        other => panic!("unsupported grouping mode {other}"),
    }
}

/// Model values of every parameter and coupling symbol, at the model's own default point.
fn parameter_point(model: &Model) -> HashMap<Atom, ComplexValue> {
    let mut point = HashMap::new();
    let parameters = model
        .parameters()
        .iter()
        .map(|parameter| (&parameter.name, parameter.value));
    let couplings = model
        .couplings()
        .iter()
        .map(|coupling| (&coupling.name, coupling.value));
    for (name, value) in parameters.chain(couplings) {
        let value = if name == "ZERO" {
            Some(ComplexValue::new(0.0, 0.0))
        } else {
            value
        };
        if let Some(value) = value {
            let variable = Atom::var(symbol!(&format!("UFO::{name}")));
            point.insert(variable.clone(), value);
            let conjugate = symbol!("spenso::conj");
            point.insert(
                Atom::var(conjugate).into_function_call(variable),
                ComplexValue::new(value.re, -value.im),
            );
        }
    }
    point
}

trait IntoCall {
    fn into_function_call(self, argument: Atom) -> Atom;
}
impl IntoCall for Atom {
    fn into_function_call(self, argument: Atom) -> Atom {
        let head = self
            .get_symbol()
            .expect("function heads are plain symbols");
        symbolica::function!(head, argument)
    }
}

fn evaluated(atom: &Atom, point: &HashMap<Atom, ComplexValue>) -> Value {
    // Bookkeeping heads (automorphism order, signs, grouping terms) become their values.
    let atom = evaluate_overall_factor(atom.as_atom_view());
    match atom.evaluate(point) {
        Ok(value) if value.re.is_finite() && value.im.is_finite() => json!([value.re, value.im]),
        Ok(_) => json!({"error": "non-finite value"}),
        Err(error) => json!({"error": error.to_string()}),
    }
}

/// The factor with its bookkeeping heads evaluated exactly, before any floating point.
fn reduced(atom: &Atom) -> String {
    evaluate_overall_factor(atom.as_atom_view()).to_canonical_string()
}

/// The labelled structure of one diagram: its interactions by vertex, and its edges as sorted
/// `[tail, head, particle, external leg]`. An external edge that is not sewn has one `null`
/// endpoint.
fn structure(diagram: &FeynmanDiagram, model: &Model) -> Value {
    let interactions: Vec<_> = diagram
        .vertices()
        .map(|(id, vertex)| {
            let rule = vertex.interaction.map(|rule| {
                &model.vertex_rule_by_id(rule).expect("vertex rule of the model").name
            });
            json!([id.0, rule])
        })
        .collect();
    let mut edges: Vec<_> = diagram
        .edges()
        .map(|(_, ends, edge)| {
            let particle = &model
                .particle_by_id(edge.particle)
                .expect("particle of the model")
                .name;
            let leg = edge
                .external
                .as_ref()
                .map(|leg| format!("{}:{}:{}", leg.state.as_str(), leg.index, leg.connection));
            (
                ends.source.map(|vertex| vertex.0),
                ends.target.map(|vertex| vertex.0),
                particle.clone(),
                leg,
            )
        })
        .collect();
    edges.sort();
    json!({"interactions": interactions, "edges": edges})
}

/// Name, structural id and labelled structure of every ungrouped diagram. Grouping consumes the
/// set, so this has to run before it; members are then checked against these identities.
fn inventory(built: &BuiltDiagramSet, model: &Model) -> Vec<Value> {
    built
        .diagrams()
        .iter()
        .zip(built.sources())
        .map(|(diagram, source)| {
            json!({
                "source_diagram": source,
                "name": diagram.name(),
                "source_id": diagram.id().expect("structural id").to_string(),
                "structure": structure(diagram, model),
            })
        })
        .collect()
}

fn histogram(grouped: &BuiltDiagramSet) -> BTreeMap<String, usize> {
    let mut sizes = BTreeMap::<usize, usize>::new();
    for group in grouped.groups() {
        *sizes.entry(group.members.len()).or_default() += 1;
    }
    sizes
        .into_iter()
        .map(|(size, count)| (size.to_string(), count))
        .collect()
}

fn report(value: &feynkit_generator::GenerationReport) -> Value {
    json!({
        "topology_count": value.topology_count.to_string(),
        "interaction_assignment_count": value.interaction_assignment_count.to_string(),
        "retained_count": value.retained_count.to_string(),
        "zero_numerator_count": value.zero_numerator_count.to_string(),
        "spectator_only_count": value.spectator_only_count.to_string(),
        "completed": value.completed,
    })
}

/// Complete group provenance with canonical and model-point-evaluated factors.
fn dump(
    path: &str,
    grouped: &BuiltDiagramSet,
    model: &Model,
    fingerprint: &str,
    ungrouped: &[Value],
) {
    grouped.validate_groups().expect("collapsed groups must validate");
    let point = parameter_point(model);
    let groups: Vec<_> = grouped
        .groups()
        .iter()
        .map(|group| {
            let master = &grouped.diagrams()[group.master];
            let members: Vec<_> = group
                .members
                .iter()
                .map(|member| {
                    json!({
                        "source_diagram": member.source_diagram,
                        "name": member.source_identity.as_ref().map(|identity| identity.name.clone()),
                        "source_id": member.source_identity.as_ref().map(|identity| identity.id.to_string()),
                        "diagram": member.diagram,
                        "ratio": member.ratio.to_canonical_string(),
                        "ratio_value": evaluated(&member.ratio, &point),
                        "overall_factor": member.overall_factor.to_canonical_string(),
                        "overall_factor_reduced": reduced(&member.overall_factor),
                        "overall_factor_value": evaluated(&member.overall_factor, &point),
                    })
                })
                .collect();
            json!({
                "master": group.master,
                "master_name": master.name(),
                "master_structure": structure(master, model),
                "master_overall_factor": master.overall_factor().to_canonical_string(),
                "master_overall_factor_reduced": reduced(master.overall_factor()),
                "master_overall_factor_value": evaluated(master.overall_factor(), &point),
                "members": members,
            })
        })
        .collect();
    let record = json!({
        "contract": CONTRACT,
        "model_fingerprint": fingerprint,
        "ungrouped": ungrouped,
        "report": report(grouped.report()),
        "groups": groups,
    });
    std::fs::write(path, serde_json::to_vec_pretty(&record).unwrap()).unwrap();
}

fn main() {
    let args: Vec<_> = std::env::args().skip(1).collect();
    assert!(
        matches!(args.get(1).map(String::as_str), Some("grouped" | "grouped-dump")),
        "usage: CASE grouped|grouped-dump [GROUPS_JSON]"
    );
    let started = Instant::now();
    let case: Case = serde_json::from_reader(BufReader::new(
        File::open(std::env::var("BENCH_CASE_FILE").expect("BENCH_CASE_FILE")).unwrap(),
    ))
    .expect("case definition");
    assert_eq!(case.name, args[0]);
    let threads: usize = std::env::var("BENCH_THREADS")
        .unwrap_or_else(|_| "1".into())
        .parse()
        .unwrap();
    let model = Arc::new(model(&case.model));
    let fingerprint: String = model
        .fingerprint()
        .as_bytes()
        .iter()
        .map(|byte| format!("{byte:02x}"))
        .collect();
    let request = request(&case, &model);
    let grouping = grouping(&case.grouping);
    grouping
        .validate_sample_count()
        .expect("grouping sample count must certify its relation");
    let numerators = NumeratorOptions::default().with_naming(Naming::prefix(&case.naming_prefix));
    let run = Run::default().threads(threads);
    let setup_ns = started.elapsed().as_nanos();
    let built = request
        .generate(Arc::clone(&model), &run)
        .expect("generation")
        .route(&numerators, &run)
        .expect("routing")
        .select(&Selection::new(), &run)
        .expect("selection")
        .numerators(&run)
        .expect("numerators");
    let built_ns = started.elapsed().as_nanos();
    let ungrouped_count = built.len();
    let ungrouped_zeros = built.report().zero_numerator_count.to_string();
    let ungrouped = (args[1] == "grouped-dump").then(|| inventory(&built, &model));
    let grouping_started_ns = started.elapsed().as_nanos();
    let grouped = built.group(&grouping, &run).expect("grouping");
    let grouped_ns = started.elapsed().as_nanos();
    assert!(grouped.report().completed, "generation did not complete");
    let group_count = grouped.groups().len();
    let member_count: usize = grouped.groups().iter().map(|group| group.members.len()).sum();
    let sizes = histogram(&grouped);
    let observed_ns = started.elapsed().as_nanos();
    if let Some(ungrouped) = &ungrouped {
        dump(&args[2], &grouped, &model, &fingerprint, ungrouped);
    }
    let generation_report = report(grouped.report());
    std::hint::black_box(&grouped);
    drop(grouped);
    let destroyed_ns = started.elapsed().as_nanos();
    println!(
        "RESULT {}",
        json!({
            "status": "ok", "engine": "feynkit", "case": case.name, "mode": args[1],
            "output_contract": CONTRACT,
            "setup_ns": setup_ns,
            "generation_ns": built_ns - setup_ns,
            "grouping_ns": grouped_ns - grouping_started_ns,
            "grouped_ns": grouped_ns,
            "observed_ns": observed_ns, "destroyed_ns": destroyed_ns,
            "elapsed_ns": started.elapsed().as_nanos(),
            "ungrouped_count": ungrouped_count,
            "ungrouped_zero_numerator_count": ungrouped_zeros,
            "group_count": group_count, "member_count": member_count,
            "group_size_histogram": sizes,
            "generation_report": generation_report,
            "model_fingerprint": fingerprint,
            "worker_threads": threads,
            "driver_pid": std::process::id(),
            "scope": "grouping_ns: BuiltDiagramSet::group (prescreening, exact sample comparison, collapse and provenance) on a freshly built, ungrouped full-numerator set; generation_ns: Request::generate -> route -> select -> numerators. Model/request setup, observation, drop and qualification dump are outside both clocks."
        })
    );
}
