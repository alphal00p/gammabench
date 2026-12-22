//! Threshold overlap-subspace search over Clarabel SOCPs.
//!
//! A standalone port of the overlap search kernel of GammaLoop's
//! `crates/gammalooprs/src/subtraction/overlap_subspace.rs` and
//! `overlap_subspace_certificate.rs` at GammaLoop PR #439 (head 178448b256, base ec5210a53a),
//! applied to the spheroid threshold fixture of that PR's own benchmark test
//! (`pair_memo_and_certificates_match_the_reference_with_fewer_solves`).
//!
//! Three strategies decide the same maximal overlap structure:
//!
//! * `fresh-dense`: the search as it stood before PR #439. Every center request, including the
//!   repeated ones, builds dense constraint rows, converts them with `CscMatrix::from` and runs a
//!   fresh Clarabel solve.
//! * `memoized-csc`: PR #439's search without pre-SOCP certification. Decisions are memoized per
//!   ordered member list, raw Clarabel answers per exact problem data, and the constraint matrix is
//!   assembled directly in compressed sparse column form.
//! * `certified-memoized-csc`: the complete PR #439 strategy. Pair decisions in the binary64
//!   normal-square domain first ask for an exact supporting-plane separation certificate and only
//!   solve the SOCP when none is found.
//!
//! All strategies share the problem layout, Clarabel's default settings, the rescaling retry and
//! the strict physical center test, so they must return bitwise identical groups and centers.

mod certificate;

use std::collections::{BTreeSet, HashMap, HashSet};
use std::hint::black_box;
use std::time::Instant;
use std::{env, error::Error, fs};

use clarabel::INFINITY_DEFAULT;
use clarabel::algebra::CscMatrix;
use clarabel::solver::SupportedConeT::{self, NonnegativeConeT, SecondOrderConeT};
use clarabel::solver::{
    DefaultSettingsBuilder, DefaultSolution, DefaultSolver, IPSolver, SolverStatus,
};
use itertools::Itertools;
use serde_json::Value;

const VERSION: &str = "gammabench-threshold-overlap-search driver 1 (clarabel 0.11.1)";

/// One threshold overlap SOCP in Clarabel's conic form: minimize `q·x` subject to `A x + s = b`
/// with `s` in the product cone of `cones`, in the layout of GammaLoop's `construct_problem`.
///
/// Variables are `[r, x_p..., k...]`. Row 0 imposes `r <= 0`. Each E-surface row imposes
/// `sum_p c_ip x_p - r <= b_i`. Each propagator contributes a second-order cone
/// `x_p >= |u_p(k)|`: its head row selects `x_p` and its tail rows hold `u_p(k) = b_p - A_p k`.
#[derive(Debug, Clone)]
pub(crate) struct ThresholdSocp {
    pub(crate) a: Vec<Vec<f64>>,
    pub(crate) b: Vec<f64>,
    pub(crate) q: Vec<f64>,
    pub(crate) cones: Vec<SupportedConeT<f64>>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Assembly {
    /// Dense rows converted by `CscMatrix::from`, as before PR #439.
    DenseConversion,
    /// Direct compressed sparse column assembly, as in PR #439.
    DirectCsc,
}

impl ThresholdSocp {
    fn solver(&self, assembly: Assembly) -> DefaultSolver {
        let variables = self.q.len();
        let settings = DefaultSettingsBuilder::default()
            .verbose(false)
            .build()
            .expect("default Clarabel settings are valid");
        let a = match assembly {
            Assembly::DenseConversion => CscMatrix::from(&self.a),
            Assembly::DirectCsc => self.constraint_matrix(),
        };
        DefaultSolver::new(
            &CscMatrix::spalloc((variables, variables), 0),
            &self.q,
            &a,
            &self.b,
            &self.cones,
            settings,
        )
        .expect("threshold SOCP data has consistent dimensions")
    }

    /// `A` in compressed sparse column form with the arrays `CscMatrix::from(&self.a)` builds,
    /// read in place.
    fn constraint_matrix(&self) -> CscMatrix<f64> {
        let (rows, columns) = (self.a.len(), self.q.len());
        assert!(
            self.a.iter().all(|row| row.len() == columns),
            "every threshold SOCP constraint row has one entry per variable"
        );
        let nonzeros = self
            .a
            .iter()
            .flatten()
            .filter(|value| **value != 0.0)
            .count();
        let mut column_starts = Vec::with_capacity(columns + 1);
        let mut row_indices = Vec::with_capacity(nonzeros);
        let mut values = Vec::with_capacity(nonzeros);
        column_starts.push(0);
        for column in 0..columns {
            for (row, entries) in self.a.iter().enumerate() {
                let value = entries[column];
                if value != 0.0 {
                    row_indices.push(row);
                    values.push(value);
                }
            }
            column_starts.push(values.len());
        }
        CscMatrix::new(rows, columns, column_starts, row_indices, values)
    }

    /// Whether Clarabel receives literally the same data, bit for bit.
    fn has_identical_data(&self, other: &Self) -> bool {
        let same_bits = |left: &[f64], right: &[f64]| {
            left.len() == right.len()
                && left
                    .iter()
                    .zip(right)
                    .all(|(left, right)| left.to_bits() == right.to_bits())
        };
        same_bits(&self.b, &other.b)
            && same_bits(&self.q, &other.q)
            && self.cones.len() == other.cones.len()
            && self
                .cones
                .iter()
                .zip(&other.cones)
                .all(|cones| match cones {
                    (NonnegativeConeT(left), NonnegativeConeT(right))
                    | (SecondOrderConeT(left), SecondOrderConeT(right)) => left == right,
                    _ => false,
                })
            && self.a.len() == other.a.len()
            && self
                .a
                .iter()
                .zip(&other.a)
                .all(|(left, right)| same_bits(left, right))
    }

    /// Whether `e_cm` and every entry lie where squaring cannot underflow or overflow.
    fn in_normal_square_domain(&self, e_cm: f64) -> bool {
        e_cm > 0.0
            && in_normal_square_range(e_cm)
            && self.b.iter().copied().all(in_normal_square_range)
            && self
                .a
                .iter()
                .flat_map(|row| row.iter().copied())
                .all(in_normal_square_range)
    }
}

fn in_normal_square_range(value: f64) -> bool {
    const MIN_NORMAL_SQUARE_INPUT: f64 = 1.0e-100;
    const MAX_NORMAL_SQUARE_INPUT: f64 = 1.0e100;
    value == 0.0
        || (value.is_finite()
            && value.abs() >= MIN_NORMAL_SQUARE_INPUT
            && value.abs() <= MAX_NORMAL_SQUARE_INPUT)
}

/// `value < -8 epsilon e_cm`, GammaLoop's `esurface_value_is_strictly_inside`.
pub(crate) fn esurface_value_is_strictly_inside(value: f64, e_cm: f64) -> bool {
    let interior_tolerance = f64::EPSILON * 8.0 * e_cm;
    value.is_finite() && value < -interior_tolerance
}

/// Raw Clarabel answers keyed by their exact data, with GammaLoop's retention bounds.
struct SocpMemo {
    entries: Vec<(ThresholdSocp, f64, DefaultSolution<f64>)>,
    capacity: usize,
    assembly: Assembly,
    fresh_solves: usize,
    hits: usize,
}

impl SocpMemo {
    const CAPACITY: usize = 8;
    const MAX_ENTRIES: usize = 8192;
    const MAX_ROWS: usize = 512;

    fn new(assembly: Assembly) -> Self {
        Self {
            entries: Vec::new(),
            capacity: Self::CAPACITY,
            assembly,
            fresh_solves: 0,
            hits: 0,
        }
    }

    fn disabled(assembly: Assembly) -> Self {
        Self {
            capacity: 0,
            ..Self::new(assembly)
        }
    }

    fn infinity_is_default() -> bool {
        clarabel::get_infinity().to_bits() == INFINITY_DEFAULT.to_bits()
    }

    fn admits(&self, problem: &ThresholdSocp, variable_scale: f64) -> bool {
        let (rows, columns) = (problem.a.len(), problem.q.len());
        let cone_rows = || {
            problem
                .cones
                .iter()
                .try_fold(0_usize, |sum, cone| match cone {
                    NonnegativeConeT(dimension) | SecondOrderConeT(dimension) if *dimension > 0 => {
                        sum.checked_add(*dimension)
                    }
                    _ => None,
                })
        };
        self.capacity > 0
            && variable_scale.is_finite()
            && Self::infinity_is_default()
            && (1..=Self::MAX_ROWS).contains(&rows)
            && columns > 0
            && rows.saturating_mul(columns).saturating_add(rows + columns) <= Self::MAX_ENTRIES
            && problem.b.len() == rows
            && problem.a.iter().all(|row| row.len() == columns)
            && cone_rows() == Some(rows)
            && problem
                .a
                .iter()
                .flatten()
                .chain(&problem.b)
                .chain(&problem.q)
                .all(|value| value.is_finite())
    }

    fn solve(&mut self, problem: &ThresholdSocp, variable_scale: f64) -> DefaultSolution<f64> {
        let admitted = self.admits(problem, variable_scale);
        if admitted
            && let Some((_, _, solution)) =
                self.entries.iter().find(|(retained, scale, _)| {
                    scale.to_bits() == variable_scale.to_bits()
                        && retained.has_identical_data(problem)
                })
        {
            self.hits += 1;
            return raw_copy(solution);
        }
        let mut solver = problem.solver(self.assembly);
        solver.solve();
        self.fresh_solves += 1;
        if admitted && self.entries.len() < self.capacity && Self::infinity_is_default() {
            self.entries
                .push((problem.clone(), variable_scale, raw_copy(&solver.solution)));
        }
        solver.solution
    }
}

fn raw_copy(solution: &DefaultSolution<f64>) -> DefaultSolution<f64> {
    DefaultSolution {
        x: solution.x.clone(),
        z: solution.z.clone(),
        s: solution.s.clone(),
        status: solution.status,
        obj_val: solution.obj_val,
        obj_val_dual: solution.obj_val_dual,
        solve_time: 0.0,
        iterations: solution.iterations,
        r_prim: solution.r_prim,
        r_dual: solution.r_dual,
    }
}

/// Spheroid thresholds of a one-loop triangle, one instance per center, each placed by its own
/// external momenta: foci `center ∓ (half, 0, 0)` and bound `B`, `E_i(k) = |k + s_i4| +
/// |k + s_i5| - B` with massless energies, as in GammaLoop's `SpheroidThresholds` test fixture.
struct Fixture {
    e_cm: f64,
    bound: f64,
    /// The spatial shifts of the two energies of each threshold.
    shifts: Vec<[[f64; 3]; 2]>,
}

type Center = [f64; 3];

impl Fixture {
    fn from_workload(workload: &Value) -> Result<(Self, usize), Box<dyn Error>> {
        let number = |key: &str| {
            workload[key]
                .as_f64()
                .ok_or_else(|| format!("workload field {key} must be a number"))
        };
        if workload["schema_version"].as_u64() != Some(1) {
            return Err("unsupported workload schema".into());
        }
        let half = number("focal_half_distance")?;
        let bound = number("bound")?;
        let e_cm = number("e_cm")?;
        let searches = workload["searches"]
            .as_u64()
            .filter(|count| (1..=10_000).contains(count))
            .ok_or("workload searches must be in 1..=10000")? as usize;
        let centers = workload["centers"]
            .as_array()
            .ok_or("workload centers must be an array")?;
        if centers.len() < 2 || centers.len() > 64 {
            return Err("workload must contain 2..=64 threshold centers".into());
        }
        let mut shifts = Vec::with_capacity(centers.len());
        for center in centers {
            let coordinates = center
                .as_array()
                .filter(|values| values.len() == 3)
                .ok_or("each center has three coordinates")?
                .iter()
                .map(|value| value.as_f64().ok_or("center coordinates are numbers"))
                .collect::<Result<Vec<_>, _>>()?;
            let [x, y, z] = [coordinates[0], coordinates[1], coordinates[2]];
            // p_a and -p_b are the foci; p_c balances them. The energy b->c carries k + p_b and
            // c->a carries k + p_b + p_c.
            let p_a = [x + half, y, z];
            let p_b = [half - x, -y, -z];
            let p_c: [f64; 3] = std::array::from_fn(|axis| -p_a[axis] - p_b[axis]);
            let s5: [f64; 3] = std::array::from_fn(|axis| p_b[axis] + p_c[axis]);
            shifts.push([p_b, s5]);
        }
        if !(half.is_finite() && bound.is_finite() && bound > 0.0 && e_cm.is_finite() && e_cm > 0.0)
        {
            return Err("workload scalars must be finite and positive".into());
        }
        Ok((
            Self {
                e_cm,
                bound,
                shifts,
            },
            searches,
        ))
    }

    fn len(&self) -> usize {
        self.shifts.len()
    }

    /// The SOCP of `members` in energy units divided by `variable_scale`, or `None` when the
    /// change of units would round the data.
    fn problem(&self, members: &[usize], variable_scale: f64) -> Option<ThresholdSocp> {
        // Two massless propagators per threshold instance; instances with their own kinematics
        // never share a propagator.
        let propagators = 2 * members.len();
        let propagator_offset = 1;
        let loop_offset = propagator_offset + propagators;
        let variables = loop_offset + 3;
        let cone_dimension = 4;
        let rows = 1 + members.len() + propagators * cone_dimension;

        let mut q = vec![0.0; variables];
        q[0] = 1.0;
        let mut cones = Vec::with_capacity(2 + propagators);
        cones.push(NonnegativeConeT(1));
        cones.push(NonnegativeConeT(members.len()));
        cones.extend((0..propagators).map(|_| SecondOrderConeT(cone_dimension)));

        let mut a = vec![vec![0.0; variables]; rows];
        let mut b = vec![0.0; rows];
        a[0][0] = 1.0;
        for (position, _) in members.iter().enumerate() {
            for energy in 0..2 {
                a[position + 1][propagator_offset + 2 * position + energy] += 1.0;
            }
            // The external shift is `-B`.
            b[position + 1] = self.bound;
            a[position + 1][0] = -1.0;
        }
        let mut row = members.len() + 1;
        for (position, &member) in members.iter().enumerate() {
            for energy in 0..2 {
                a[row][propagator_offset + 2 * position + energy] = -1.0;
                row += 1;
                let shift = self.shifts[member][energy];
                for axis in 0..3 {
                    b[row + axis] = shift[axis];
                    a[row + axis][loop_offset + axis] = -1.0;
                }
                row += 3;
            }
        }
        if variable_scale != 1.0
            && b
                .iter()
                .any(|value| (value / variable_scale) * variable_scale != *value)
        {
            return None;
        }
        for value in &mut b {
            *value /= variable_scale;
        }
        Some(ThresholdSocp { a, b, q, cones })
    }

    /// Whether `center` lies strictly inside every member beyond the roundoff of its value, as
    /// `Esurface::is_inside_beyond_roundoff` requires at PR #439.
    fn is_inside(&self, members: &[usize], center: &Center) -> bool {
        center.iter().all(|value| value.is_finite())
            && members.iter().all(|&member| {
                let mut energies = 0.0;
                let mut magnitude = self.bound.abs();
                for shift in &self.shifts[member] {
                    let momentum: [f64; 3] = std::array::from_fn(|axis| center[axis] + shift[axis]);
                    energies += (momentum[0] * momentum[0]
                        + momentum[1] * momentum[1]
                        + momentum[2] * momentum[2])
                        .sqrt();
                    magnitude += center.iter().chain(shift).map(|value| value.abs()).sum::<f64>();
                }
                let value = energies - self.bound;
                esurface_value_is_strictly_inside(value, self.e_cm)
                    && value < -(f64::EPSILON * 16.0 * (magnitude + self.e_cm))
            })
    }
}

/// A strictly interior center of `members`, solved at scale one and, if neither a center nor
/// primal infeasibility results, at scale two. The certificate rescues that PR #439 adds after
/// two unresolved solves are not part of this kernel: an unresolved problem fails the run.
fn find_center(
    memo: &mut SocpMemo,
    fixture: &Fixture,
    members: &[usize],
    mut physical_problem: Option<ThresholdSocp>,
) -> Result<Option<Center>, String> {
    let mut attempts = Vec::with_capacity(2);
    for variable_scale in [1.0, 2.0] {
        let problem = match physical_problem.take() {
            Some(problem) if variable_scale == 1.0 => problem,
            _ => match fixture.problem(members, variable_scale) {
                Some(problem) => problem,
                None => {
                    attempts.push(format!("scale={variable_scale}: inexact change of units"));
                    continue;
                }
            },
        };
        let mut solution = memo.solve(&problem, variable_scale);
        for coordinate in &mut solution.x {
            *coordinate *= variable_scale;
        }
        let x = &solution.x;
        let center = [x[x.len() - 3], x[x.len() - 2], x[x.len() - 1]];
        if fixture.is_inside(members, &center) {
            return Ok(Some(center));
        }
        if solution.status == SolverStatus::PrimalInfeasible {
            return Ok(None);
        }
        attempts.push(format!(
            "scale={variable_scale}: {:?} without a strictly interior center",
            solution.status
        ));
    }
    Err(format!(
        "unresolved threshold SOCP for members {members:?}: {}",
        attempts.join("; ")
    ))
}

/// One overlap group: its members, the remaining thresholds and its center.
#[derive(Debug, Clone, PartialEq)]
struct Group {
    members: Vec<usize>,
    complement: Vec<usize>,
    center: Center,
}

#[derive(Default)]
struct Counters {
    clarabel_solves: usize,
    reused_answers: usize,
    reused_centers: usize,
    certified_pairs: usize,
}

fn fill_in_complements(groups: &mut [Group], count: usize) {
    for group in groups {
        group.complement = (0..count)
            .filter(|id| !group.members.contains(id))
            .collect();
    }
}

/// The pairs of thresholds with a strictly interior common center.
struct Pairs {
    data: HashSet<(usize, usize)>,
    has_pair_with: Vec<Vec<usize>>,
}

impl Pairs {
    fn new_empty(count: usize) -> Self {
        Self {
            data: HashSet::with_capacity(count * count.saturating_sub(1) / 2),
            has_pair_with: vec![Vec::with_capacity(count); count],
        }
    }

    fn insert(&mut self, left: usize, right: usize) {
        self.data.insert((left.min(right), left.max(right)));
        self.has_pair_with[left].push(right);
        self.has_pair_with[right].push(left);
    }

    fn pair_exists(&self, left: usize, right: usize) -> bool {
        self.data.contains(&(left.min(right), left.max(right)))
    }

    /// Sorted candidate groups of `length` pairwise-overlapping thresholds not contained in a
    /// group of `groups`, in lexicographic order.
    fn candidates(&self, count: usize, length: usize, groups: &[Group]) -> BTreeSet<Vec<usize>> {
        let mut result = BTreeSet::new();
        for first in 0..count {
            for remaining in self.has_pair_with[first]
                .iter()
                .copied()
                .filter(|&id| id > first)
                .combinations(length - 1)
            {
                if !remaining
                    .iter()
                    .tuple_combinations()
                    .all(|(&left, &right)| self.pair_exists(left, right))
                {
                    continue;
                }
                let mut candidate = vec![first];
                candidate.extend(remaining);
                candidate.sort_unstable();
                let contained = groups
                    .iter()
                    .any(|group| candidate.iter().all(|id| group.members.contains(id)));
                if !contained {
                    result.insert(candidate);
                }
            }
        }
        result
    }
}

/// The shared order of both searches after the global checks: all members, the pair table,
/// isolated thresholds, then candidate groups from the largest size down.
fn maximal_overlap(
    count: usize,
    center: &mut impl FnMut(&[usize]) -> Result<Option<Center>, String>,
    pair_center: &mut impl FnMut(usize, usize) -> Result<Option<Center>, String>,
) -> Result<Vec<Group>, String> {
    let all = (0..count).collect_vec();
    let mut groups = Vec::new();
    if let Some(found) = center(&all)? {
        groups.push(Group {
            members: all,
            complement: vec![],
            center: found,
        });
        fill_in_complements(&mut groups, count);
        return Ok(groups);
    }
    let mut pairs = Pairs::new_empty(count);
    for (left, right) in (0..count).tuple_combinations() {
        if pair_center(left, right)?.is_some() {
            pairs.insert(left, right);
        }
    }
    for member in 0..count {
        if pairs.has_pair_with[member].is_empty() {
            let found = center(&[member])?
                .ok_or_else(|| format!("no center of isolated threshold {member}"))?;
            groups.push(Group {
                members: vec![member],
                complement: vec![],
                center: found,
            });
        }
    }
    let largest = pairs.has_pair_with.iter().map(Vec::len).max().unwrap_or(0);
    for size in (2..=largest + 1).rev() {
        for subset in pairs.candidates(count, size, &groups) {
            if let Some(found) = center(&subset)? {
                groups.push(Group {
                    members: subset,
                    complement: vec![],
                    center: found,
                });
            }
        }
    }
    fill_in_complements(&mut groups, count);
    Ok(groups)
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
enum Strategy {
    FreshDense,
    MemoizedCsc,
    CertifiedMemoizedCsc,
}

impl Strategy {
    fn parse(name: &str) -> Option<Self> {
        match name {
            "fresh-dense" => Some(Self::FreshDense),
            "memoized-csc" => Some(Self::MemoizedCsc),
            "certified-memoized-csc" => Some(Self::CertifiedMemoizedCsc),
            _ => None,
        }
    }

    fn name(self) -> &'static str {
        match self {
            Self::FreshDense => "fresh-dense",
            Self::MemoizedCsc => "memoized-csc",
            Self::CertifiedMemoizedCsc => "certified-memoized-csc",
        }
    }
}

/// One complete overlap search with fresh per-search state.
fn search(fixture: &Fixture, strategy: Strategy) -> Result<(Vec<Group>, Counters), String> {
    let count = fixture.len();
    match strategy {
        Strategy::FreshDense => {
            // Every request is solved afresh, as before decisions were shared or certified.
            let memo = std::cell::RefCell::new(SocpMemo::disabled(Assembly::DenseConversion));
            let mut center =
                |members: &[usize]| find_center(&mut memo.borrow_mut(), fixture, members, None);
            let mut pair_center = |left: usize, right: usize| {
                find_center(&mut memo.borrow_mut(), fixture, &[left, right], None)
            };
            let groups = maximal_overlap(count, &mut center, &mut pair_center)?;
            let memo = memo.into_inner();
            Ok((
                groups,
                Counters {
                    clarabel_solves: memo.fresh_solves,
                    reused_answers: memo.hits,
                    ..Counters::default()
                },
            ))
        }
        Strategy::MemoizedCsc | Strategy::CertifiedMemoizedCsc => {
            let precertify = strategy == Strategy::CertifiedMemoizedCsc;
            let state = std::cell::RefCell::new((
                SocpMemo::new(Assembly::DirectCsc),
                HashMap::<Vec<usize>, Option<Center>>::default(),
                Counters::default(),
            ));
            let mut center = |members: &[usize]| {
                let (memo, centers, counters) = &mut *state.borrow_mut();
                if let Some(found) = centers.get(members) {
                    counters.reused_centers += 1;
                    return Ok(*found);
                }
                let found = find_center(memo, fixture, members, None)?;
                centers.insert(members.to_vec(), found);
                Ok(found)
            };
            let mut pair_center = |left: usize, right: usize| {
                let (memo, centers, counters) = &mut *state.borrow_mut();
                let pair = [left, right];
                if let Some(found) = centers.get(pair.as_slice()) {
                    counters.reused_centers += 1;
                    return Ok(*found);
                }
                let prepared = if precertify {
                    let prepared = fixture.problem(&pair, 1.0);
                    if let Some(problem) = prepared.as_ref()
                        && problem.in_normal_square_domain(fixture.e_cm)
                        && problem
                            .supporting_plane_separated_pair(fixture.e_cm)
                            .is_some()
                    {
                        counters.certified_pairs += 1;
                        centers.insert(pair.to_vec(), None);
                        return Ok(None);
                    }
                    prepared
                } else {
                    None
                };
                let found = find_center(memo, fixture, &pair, prepared)?;
                centers.insert(pair.to_vec(), found);
                Ok(found)
            };
            let groups = maximal_overlap(count, &mut center, &mut pair_center)?;
            let (memo, _, mut counters) = state.into_inner();
            counters.clarabel_solves = memo.fresh_solves;
            counters.reused_answers = memo.hits;
            Ok((groups, counters))
        }
    }
}

fn groups_json(groups: &[Group]) -> String {
    let list = |ids: &[usize]| ids.iter().map(usize::to_string).join(",");
    groups
        .iter()
        .map(|group| {
            format!(
                "{{\"members\":[{}],\"complement\":[{}],\"center_bits\":[{}]}}",
                list(&group.members),
                list(&group.complement),
                group
                    .center
                    .iter()
                    .map(|value| format!("\"{:016x}\"", value.to_bits()))
                    .join(",")
            )
        })
        .join(",")
}

fn same_groups(left: &[Group], right: &[Group]) -> bool {
    left.len() == right.len()
        && left.iter().zip(right).all(|(left, right)| {
            left.members == right.members
                && left.complement == right.complement
                && left
                    .center
                    .iter()
                    .zip(&right.center)
                    .all(|(left, right)| left.to_bits() == right.to_bits())
        })
}

fn main() -> Result<(), Box<dyn Error>> {
    let arguments: Vec<String> = env::args().skip(1).collect();
    if arguments.as_slice() == ["--version"] {
        println!("{VERSION}");
        return Ok(());
    }
    let [strategy, workload] = arguments.as_slice() else {
        return Err("usage: threshold-overlap-search STRATEGY WORKLOAD.json".into());
    };
    let strategy = Strategy::parse(strategy).ok_or("unknown strategy")?;
    let workload: Value = serde_json::from_str(&fs::read_to_string(workload)?)?;
    let (fixture, searches) = Fixture::from_workload(&workload)?;

    // An untimed preliminary search supplies the structure every timed search must reproduce.
    let (expected, counters) = search(&fixture, strategy)?;

    let mut results = Vec::with_capacity(searches);
    let started = Instant::now();
    for _ in 0..searches {
        results.push(black_box(search(black_box(&fixture), strategy)));
    }
    let elapsed = started.elapsed().as_nanos();
    black_box(&results);
    let search_ns = elapsed / searches as u128;

    // Every timed search must reproduce the groups, centers and work counts bitwise.
    for result in results {
        let (groups, repeat) = result?;
        if !same_groups(&groups, &expected)
            || repeat.clarabel_solves != counters.clarabel_solves
            || repeat.reused_answers != counters.reused_answers
            || repeat.reused_centers != counters.reused_centers
            || repeat.certified_pairs != counters.certified_pairs
        {
            return Err("a timed search differs from the preliminary search".into());
        }
    }
    // Each group's center lies strictly inside every member, every threshold belongs to a group,
    // and no group contains another.
    let count = fixture.len();
    for group in &expected {
        if !fixture.is_inside(&group.members, &group.center) {
            return Err(format!("center of group {:?} is not interior", group.members).into());
        }
    }
    if !(0..count).all(|id| expected.iter().any(|group| group.members.contains(&id))) {
        return Err("a threshold belongs to no overlap group".into());
    }
    for (left, right) in expected.iter().tuple_combinations() {
        let contains = |outer: &Group, inner: &Group| {
            inner.members.iter().all(|id| outer.members.contains(id))
        };
        if contains(left, right) || contains(right, left) {
            return Err("an overlap group contains another".into());
        }
    }

    let members = expected
        .iter()
        .map(|group| format!("[{}]", group.members.iter().join(",")))
        .join(",");
    println!(
        "RESULT {{\"search_ns\":{search_ns},\"searches\":{searches},\"strategy\":\"{}\",\"surfaces\":{count},\"group_count\":{},\"group_members\":[{members}],\"overlap_groups\":[{}],\"clarabel_solves\":{},\"reused_answers\":{},\"reused_centers\":{},\"certified_pairs\":{}}}",
        strategy.name(),
        expected.len(),
        groups_json(&expected),
        counters.clarabel_solves,
        counters.reused_answers,
        counters.reused_centers,
        counters.certified_pairs,
    );
    Ok(())
}
