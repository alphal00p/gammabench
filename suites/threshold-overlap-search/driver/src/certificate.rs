//! Exact supporting-plane separation certificates for threshold overlap SOCPs.
//!
//! A port of the pre-SOCP path of GammaLoop PR #439's `overlap_subspace_certificate.rs`:
//! `supporting_plane_separated_pair` proposes, for each pair of two-energy E-surfaces of a single
//! loop momentum, a dual ray from the plane between their spheroidal regions. The ray is repaired
//! on the pair problem in exact rational arithmetic and accepted only if it verifies exactly on
//! the literal `f64` data: `z` lies in the dual cone, `Aᵀz = 0`, and `bᵀz / weight` stays below
//! the strict interior tolerance at `e_cm`. GammaLoop uses Symbolica rationals, which keep values
//! below 128 bits inline; this port uses `dashu-ratio` rationals, which do the same, with
//! identical exact semantics.

use std::array;
use std::iter;
use std::ops::Range;

use clarabel::solver::SupportedConeT;
use itertools::Itertools;
use dashu_base::{Abs, Sign};
use dashu_ratio::RBig;

use crate::{ThresholdSocp, esurface_value_is_strictly_inside};

type Rational = RBig;

const EXPONENT_BITS: u64 = 0x7ff0_0000_0000_0000;

/// The rows and columns of a threshold SOCP in the `construct_problem` layout.
#[derive(Debug, Clone, PartialEq, Eq)]
struct Layout {
    surfaces: Range<usize>,
    cones: Vec<(usize, Range<usize>)>,
    loops: Range<usize>,
}

impl Layout {
    fn tails(&self) -> impl Iterator<Item = usize> + '_ {
        self.cones.iter().flat_map(|(_, tails)| tails.clone())
    }
}

type Vector = [f64; 3];

fn sub(left: Vector, right: Vector) -> Vector {
    array::from_fn(|axis| left[axis] - right[axis])
}

fn add(left: Vector, right: Vector) -> Vector {
    array::from_fn(|axis| left[axis] + right[axis])
}

fn scale(vector: Vector, factor: f64) -> Vector {
    array::from_fn(|axis| vector[axis] * factor)
}

fn dot(left: Vector, right: Vector) -> f64 {
    left[0] * right[0] + left[1] * right[1] + left[2] * right[2]
}

fn norm(vector: Vector) -> f64 {
    dot(vector, vector).sqrt()
}

/// The region `‖k - p_1‖ + ‖k - p_2‖ <= B` of a two-energy E-surface (see GammaLoop's
/// `Spheroid`).
struct Spheroid {
    energies: [usize; 2],
    center: Vector,
    axis: Vector,
    reduced: f64,
    radius: f64,
}

impl Spheroid {
    /// The point of the region that maximizes `k·u` for the unit `direction` `u`.
    fn support(&self, direction: Vector) -> Vector {
        let along = dot(self.axis, direction);
        let factor = self.radius / (self.reduced + along * along).sqrt();
        add(
            self.center,
            scale(
                add(scale(direction, self.reduced), scale(self.axis, along)),
                factor,
            ),
        )
    }
}

impl ThresholdSocp {
    /// The first pair of E-surfaces that a supporting-plane ray proves disjoint, by a margin above
    /// the strict interior tolerance at `e_cm`.
    pub(crate) fn supporting_plane_separated_pair(&self, e_cm: f64) -> Option<[usize; 2]> {
        if !e_cm.is_finite() || e_cm < 0.0 {
            return None;
        }
        let layout = self.layout()?;
        let unit = power_of_two_unit(&self.b)?;
        (0..layout.surfaces.len())
            .tuple_combinations()
            .map(|(first, second)| [first, second])
            .find(|&pair| {
                self.supporting_plane_ray(&layout, pair, unit)
                    .is_some_and(|ray| self.certifies_separation_of(&layout, &pair, &ray, e_cm))
            })
    }

    fn certifies_separation_of(
        &self,
        layout: &Layout,
        surfaces: &[usize],
        ray: &[f64],
        e_cm: f64,
    ) -> bool {
        let surface_rows = layout
            .surfaces
            .clone()
            .filter(|row| surfaces.contains(&(row - layout.surfaces.start)))
            .collect::<Vec<_>>();
        if surface_rows.len() != surfaces.len() {
            return false;
        }
        let (restricted, rows) = self.restricted(layout, &surface_rows);
        let Some(restricted_layout) = restricted.layout() else {
            return false;
        };
        let restricted_ray = rows.iter().map(|&row| ray[row]).collect::<Vec<_>>();
        let Some(repaired) = restricted.repaired_ray(&restricted_layout, &restricted_ray) else {
            return false;
        };
        let mut certificate = vec![Rational::ZERO; self.b.len()];
        for (row, value) in rows.into_iter().zip(repaired) {
            certificate[row] = value;
        }
        self.verifies(layout, &certificate, e_cm)
    }

    fn restricted(&self, layout: &Layout, surface_rows: &[usize]) -> (Self, Vec<usize>) {
        let cones = (0..layout.cones.len())
            .filter(|&cone| surface_rows.iter().any(|&row| self.a[row][1 + cone] != 0.0))
            .collect::<Vec<_>>();
        let rows = iter::once(0)
            .chain(surface_rows.iter().copied())
            .chain(cones.iter().flat_map(|&cone| {
                let (head, tails) = &layout.cones[cone];
                iter::once(*head).chain(tails.clone())
            }))
            .collect::<Vec<_>>();
        let columns = iter::once(0)
            .chain(cones.iter().map(|cone| 1 + cone))
            .chain(layout.loops.clone())
            .collect::<Vec<_>>();
        let restricted = Self {
            a: rows
                .iter()
                .map(|&row| columns.iter().map(|&column| self.a[row][column]).collect())
                .collect(),
            b: rows.iter().map(|&row| self.b[row]).collect(),
            q: columns.iter().map(|&column| self.q[column]).collect(),
            cones: [
                SupportedConeT::NonnegativeConeT(1),
                SupportedConeT::NonnegativeConeT(surface_rows.len()),
            ]
            .into_iter()
            .chain(cones.iter().map(|&cone| self.cones[2 + cone].clone()))
            .collect(),
        };
        (restricted, rows)
    }

    fn layout(&self) -> Option<Layout> {
        let (rows, columns) = (self.b.len(), self.q.len());
        if self.a.len() != rows
            || self.a.iter().any(|row| row.len() != columns)
            || self
                .a
                .iter()
                .flatten()
                .chain(&self.b)
                .any(|value| !value.is_finite())
        {
            return None;
        }
        let [
            SupportedConeT::NonnegativeConeT(1),
            SupportedConeT::NonnegativeConeT(surface_count),
            propagators @ ..,
        ] = self.cones.as_slice()
        else {
            return None;
        };
        let surfaces = 1..1 + *surface_count;
        let loops = 1 + propagators.len()..columns;
        if surfaces.is_empty() || loops.start > columns {
            return None;
        }
        let mut cones = Vec::with_capacity(propagators.len());
        let mut head = surfaces.end;
        for cone in propagators {
            let &SupportedConeT::SecondOrderConeT(dimension) = cone else {
                return None;
            };
            if dimension < 2 {
                return None;
            }
            cones.push((head, head + 1..head + dimension));
            head += dimension;
        }
        if head != rows {
            return None;
        }
        let is_unit_row = |row: usize, column: usize, value: f64| {
            self.a[row]
                .iter()
                .enumerate()
                .all(|(index, entry)| *entry == if index == column { value } else { 0.0 })
        };
        if !is_unit_row(0, 0, 1.0) || self.b[0] != 0.0 {
            return None;
        }
        if surfaces.clone().any(|row| {
            let entries = &self.a[row];
            entries[0] != -1.0
                || entries[1..loops.start].iter().any(|entry| *entry < 0.0)
                || entries[loops.clone()].iter().any(|entry| *entry != 0.0)
        }) {
            return None;
        }
        for (cone, (head, tails)) in cones.iter().enumerate() {
            if !is_unit_row(*head, 1 + cone, -1.0)
                || self.b[*head] != 0.0
                || tails
                    .clone()
                    .any(|row| self.a[row][..loops.start].iter().any(|entry| *entry != 0.0))
            {
                return None;
            }
        }
        Some(Layout {
            surfaces,
            cones,
            loops,
        })
    }

    fn repaired_ray(&self, layout: &Layout, ray: &[f64]) -> Option<Vec<Rational>> {
        if ray.len() != self.b.len() {
            return None;
        }
        let mut z = ray
            .iter()
            .map(|value| from_float(*value))
            .collect::<Option<Vec<_>>>()?;
        for multiplier in &mut z[layout.surfaces.clone()] {
            if multiplier.sign() == Sign::Negative {
                *multiplier = Rational::ZERO;
            }
        }
        self.project_tails(layout, &mut z);

        let multiplicity = |row: usize, cone: usize| exact(self.a[row][1 + cone]);
        let mut heads = (0..layout.cones.len())
            .map(|cone| {
                sum(layout
                    .surfaces
                    .clone()
                    .filter(|row| self.a[*row][1 + cone] != 0.0)
                    .map(|row| &multiplicity(row, cone) * &z[row]))
            })
            .collect::<Vec<_>>();
        for (cone, (_, tails)) in layout.cones.iter().enumerate() {
            let tail_square = sum(tails.clone().map(|row| &z[row] * &z[row]));
            if &heads[cone] * &heads[cone] >= tail_square {
                continue;
            }
            let root = verified_upper_bound(to_f64(&tail_square).sqrt(), |root| {
                root * root >= tail_square
            })?;
            let (owner, occurrences) = layout
                .surfaces
                .clone()
                .map(|row| (row, multiplicity(row, cone)))
                .filter(|(_, occurrences)| !occurrences.is_zero())
                .min_by(|(left, left_occurrences), (right, right_occurrences)| {
                    (&exact(self.b[*left]) / left_occurrences)
                        .cmp(&(&exact(self.b[*right]) / right_occurrences))
                })?;
            let raise = &(&exact(root) - &heads[cone]) / &occurrences;
            for (other, head) in heads.iter_mut().enumerate() {
                *head += &multiplicity(owner, other) * &raise;
            }
            z[owner] += raise;
        }
        for ((head_row, _), head) in layout.cones.iter().zip(heads) {
            z[*head_row] = head;
        }
        z[0] = sum(layout.surfaces.clone().map(|row| z[row].clone()));
        Some(z)
    }

    /// Subtracts from the cone tails their least-squares component along the loop-momentum
    /// columns by exact elimination on the normal equations.
    fn project_tails(&self, layout: &Layout, z: &mut [Rational]) {
        let tails = layout.tails().collect::<Vec<_>>();
        let entry = |row: usize, column: usize| exact(self.a[row][column]);
        let nonzero = |row: &usize, column: usize| self.a[*row][column] != 0.0;
        let residual = layout
            .loops
            .clone()
            .map(|column| {
                sum(tails
                    .iter()
                    .filter(|row| nonzero(row, column))
                    .map(|&row| &entry(row, column) * &z[row]))
            })
            .collect::<Vec<_>>();
        if residual.iter().all(Rational::is_zero) {
            return;
        }
        let size = layout.loops.len();
        let gram = layout
            .loops
            .clone()
            .map(|left| {
                layout
                    .loops
                    .clone()
                    .map(|right| {
                        sum(tails
                            .iter()
                            .filter(|row| nonzero(row, left) && nonzero(row, right))
                            .map(|&row| &entry(row, left) * &entry(row, right)))
                    })
                    .collect::<Vec<_>>()
            })
            .collect::<Vec<_>>();
        let correction = solve_any(gram, residual, size)
            .expect("normal equations are consistent in exact arithmetic");
        for &row in &tails {
            z[row] -= sum(layout
                .loops
                .clone()
                .zip(&correction)
                .filter(|(column, _)| nonzero(&row, *column))
                .map(|(column, component)| &entry(row, column) * component));
        }
    }

    fn verifies(&self, layout: &Layout, z: &[Rational], e_cm: f64) -> bool {
        let mut start = 0;
        for cone in &self.cones {
            let (dimension, in_cone) = match *cone {
                SupportedConeT::NonnegativeConeT(dimension) => (
                    dimension,
                    z[start..start + dimension]
                        .iter()
                        .all(|value| value.sign() != Sign::Negative),
                ),
                SupportedConeT::SecondOrderConeT(dimension) => {
                    let Some((head, tail)) = z[start..start + dimension].split_first() else {
                        return false;
                    };
                    (
                        dimension,
                        head.sign() != Sign::Negative
                            && head * head >= sum(tail.iter().map(|value| value * value)),
                    )
                }
                _ => return false,
            };
            if !in_cone {
                return false;
            }
            start += dimension;
        }
        let stationary = (0..self.q.len()).all(|column| {
            sum(self
                .a
                .iter()
                .zip(z)
                .filter(|(row, value)| row[column] != 0.0 && !value.is_zero())
                .map(|(row, value)| &exact(row[column]) * value))
            .is_zero()
        });
        if !stationary {
            return false;
        }
        let b_dot_z = sum(self
            .b
            .iter()
            .zip(z)
            .filter(|(constant, value)| **constant != 0.0 && !value.is_zero())
            .map(|(constant, value)| &exact(*constant) * value));
        if b_dot_z.sign() != Sign::Negative {
            return false;
        }
        let weight = sum(layout
            .surfaces
            .clone()
            .chain(layout.tails())
            .map(|row| z[row].clone().abs()));
        if weight.is_zero() {
            return false;
        }
        let ratio = &b_dot_z / &weight;
        verified_upper_bound(to_f64(&ratio), |bound| *bound >= ratio)
            .is_some_and(|bound| esurface_value_is_strictly_inside(bound, e_cm))
    }

    fn energy(&self, layout: &Layout, cone: usize, momenta: &[f64], unit: f64) -> Option<(f64, Vec<f64>)> {
        let shift = self.shift(layout, cone, momenta, unit);
        let norm = shift.iter().map(|value| value * value).sum::<f64>().sqrt();
        (norm.is_finite() && norm > 0.0)
            .then(|| (norm, shift.iter().map(|value| value / norm).collect()))
    }

    fn shift(&self, layout: &Layout, cone: usize, momenta: &[f64], unit: f64) -> Vec<f64> {
        layout.cones[cone]
            .1
            .clone()
            .map(|row| {
                self.b[row] / unit
                    - layout
                        .loops
                        .clone()
                        .zip(momenta)
                        .map(|(column, momentum)| self.a[row][column] * momentum)
                        .sum::<f64>()
            })
            .collect()
    }

    fn supporting_plane_ray(&self, layout: &Layout, surfaces: [usize; 2], unit: f64) -> Option<Vec<f64>> {
        if layout.loops.len() != 3
            || surfaces[0] == surfaces[1]
            || surfaces
                .iter()
                .any(|&position| position >= layout.surfaces.len())
        {
            return None;
        }
        let rows = surfaces.map(|surface| layout.surfaces.start + surface);
        let [first, second] = rows.map(|row| self.spheroid(layout, row, unit));
        let regions = [first?, second?];
        let offset = sub(regions[1].center, regions[0].center);
        let distance = norm(offset);
        if !distance.is_finite() || distance <= 0.0 {
            return None;
        }
        let direction = scale(offset, distance.recip());
        let supports = [
            regions[0].support(direction),
            regions[1].support(scale(direction, -1.0)),
        ];
        let mut directions = Vec::with_capacity(4);
        let mut gradients = [[0.0; 3]; 2];
        for (surface, (region, support)) in regions.iter().zip(supports).enumerate() {
            for &cone in &region.energies {
                let (_, unit_shift) = self.energy(layout, cone, &support, unit)?;
                let tails = layout.cones[cone].1.clone();
                for (axis, column) in layout.loops.clone().enumerate() {
                    gradients[surface][axis] -= tails
                        .clone()
                        .zip(&unit_shift)
                        .map(|(row, component)| self.a[row][column] * component)
                        .sum::<f64>();
                }
                directions.push((surface, cone, unit_shift));
            }
        }
        let [first_norm, second_norm] = gradients.map(norm);
        let multipliers = [second_norm, first_norm];
        if multipliers
            .iter()
            .any(|multiplier| !multiplier.is_finite() || *multiplier <= 0.0)
        {
            return None;
        }
        let mut ray = vec![0.0; self.b.len()];
        ray[0] = multipliers.iter().sum();
        for (row, multiplier) in rows.into_iter().zip(multipliers) {
            ray[row] = multiplier;
        }
        for (surface, cone, unit_shift) in directions {
            let (head, tails) = &layout.cones[cone];
            ray[*head] += multipliers[surface];
            for (row, component) in tails.clone().zip(unit_shift) {
                ray[row] -= multipliers[surface] * component;
            }
        }
        Some(ray)
    }

    fn spheroid(&self, layout: &Layout, row: usize, unit: f64) -> Option<Spheroid> {
        let mut cones = (0..layout.cones.len()).filter(|&cone| self.a[row][1 + cone] != 0.0);
        let (Some(first), Some(second), None) = (cones.next(), cones.next(), cones.next()) else {
            return None;
        };
        let energies = [first, second];
        if energies.iter().any(|&cone| self.a[row][1 + cone] != 1.0) {
            return None;
        }
        let [first, second] = energies.map(|cone| self.focus(layout, cone, unit));
        let [(first_focus, first_mass), (second_focus, second_mass)] = [first?, second?];
        let bound = self.b[row] / unit;
        let axis = sub(second_focus, first_focus);
        let reduced = bound * bound - dot(axis, axis);
        let along =
            (reduced + first_mass * first_mass - second_mass * second_mass) / (2.0 * reduced);
        let radius_squared = along * along - first_mass * first_mass / reduced;
        let masses = first_mass.abs() + second_mass.abs();
        if !bound.is_finite()
            || bound <= 0.0
            || !reduced.is_finite()
            || reduced <= masses * masses
            || !radius_squared.is_finite()
            || radius_squared <= 0.0
        {
            return None;
        }
        Some(Spheroid {
            energies,
            center: add(first_focus, scale(axis, along)),
            axis,
            reduced,
            radius: radius_squared.sqrt(),
        })
    }

    fn focus(&self, layout: &Layout, cone: usize, unit: f64) -> Option<(Vector, f64)> {
        let tails = layout.cones[cone].1.clone();
        if !(3..=4).contains(&tails.len()) {
            return None;
        }
        let sign = self.a[tails.start][layout.loops.start];
        let routed = (0..3).all(|axis| {
            layout
                .loops
                .clone()
                .enumerate()
                .all(|(column_axis, column)| {
                    self.a[tails.start + axis][column]
                        == if column_axis == axis { sign } else { 0.0 }
                })
        });
        if sign.abs() != 1.0 || !routed {
            return None;
        }
        let mass = match tails.len() {
            4 => {
                let row = tails.end - 1;
                if layout
                    .loops
                    .clone()
                    .any(|column| self.a[row][column] != 0.0)
                {
                    return None;
                }
                self.b[row] / unit
            }
            _ => 0.0,
        };
        let focus: Vector = array::from_fn(|axis| sign * self.b[tails.start + axis] / unit);
        Some((focus, mass))
    }
}

fn exact(value: f64) -> Rational {
    from_float(value).expect("threshold SOCP data is finite")
}

fn to_f64(value: &Rational) -> f64 {
    value.to_f64().value()
}

fn from_float(value: f64) -> Option<Rational> {
    Rational::try_from(value).ok()
}

fn power_of_two_unit<'a>(values: impl IntoIterator<Item = &'a f64>) -> Option<f64> {
    let largest = values
        .into_iter()
        .fold(0.0, |largest: f64, value| largest.max(value.abs()));
    largest
        .is_normal()
        .then(|| f64::from_bits(largest.to_bits() & EXPONENT_BITS))
}

fn sum(terms: impl Iterator<Item = Rational>) -> Rational {
    terms.fold(Rational::ZERO, |mut total, term| {
        total += term;
        total
    })
}

/// Steps `estimate` upwards until its exact value satisfies `bounds`, at most eight times.
fn verified_upper_bound(mut estimate: f64, bounds: impl Fn(&Rational) -> bool) -> Option<f64> {
    for _ in 0..8 {
        if bounds(&from_float(estimate)?) {
            return Some(estimate);
        }
        estimate = estimate.next_up();
    }
    None
}

/// Any exact solution of the square system `matrix · x = rhs`, with free variables at zero, or
/// `None` if the system is inconsistent.
fn solve_any(mut matrix: Vec<Vec<Rational>>, mut rhs: Vec<Rational>, size: usize) -> Option<Vec<Rational>> {
    let mut pivots = Vec::with_capacity(size);
    let mut row = 0;
    for column in 0..size {
        let Some(pivot) = (row..size).find(|&candidate| !matrix[candidate][column].is_zero())
        else {
            continue;
        };
        matrix.swap(row, pivot);
        rhs.swap(row, pivot);
        let inverse = Rational::ONE / &matrix[row][column];
        for entry in &mut matrix[row][column..] {
            *entry *= &inverse;
        }
        rhs[row] *= &inverse;
        for other in 0..size {
            if other != row && !matrix[other][column].is_zero() {
                let factor = matrix[other][column].clone();
                for index in column..size {
                    let delta = &factor * &matrix[row][index];
                    matrix[other][index] -= delta;
                }
                let delta = &factor * &rhs[row];
                rhs[other] -= delta;
            }
        }
        pivots.push(column);
        row += 1;
    }
    if rhs[row..].iter().any(|value| !value.is_zero()) {
        return None;
    }
    let mut solution = vec![Rational::ZERO; size];
    for (index, column) in pivots.into_iter().enumerate() {
        solution[column] = rhs[index].clone();
    }
    Some(solution)
}
