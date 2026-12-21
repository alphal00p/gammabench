"""Write the synthetic BMHV settled-summand fixtures.

Usage::

    python generate_bmhv_settled_summands.py simplify > bmhv-settled-simplify.expr
    python generate_bmhv_settled_summands.py projection > bmhv-settled-projection.expr

Each expression is a large flat BMHV sum in which most top-level summands are
already settled (fixed points of every tensor pass) and a few weighted active
products need several passes, in the BMHV spaces of ``d`` (full ``mink(d)``),
``slice(d, 0, 4)`` (barred) and ``slice(d, 4, dh)`` (hatted). Every summand
shares the two free full indices ``mu`` and ``nu``.

A settled summand ``i`` is a distinct weight ``(2 i + 1) c_b...`` (one coupling
``c_b`` per set bit ``b`` of ``i``) times three barred invariants
``g(p_a, p_b)`` of the compact vectors ``p0``..``p5``, two hatted invariants on
every ``hatted_every``-th summand, and either the free full metric
``g(mu, nu)`` (``i`` divisible by 3) or two full vectors on ``mu`` and ``nu``.

The active products, each with its own weight ``w_k``, are closed cycles
``Π(a, x) Π(a, y) g(x, y)`` of embeddings of full indices in barred (or, for
odd cycles of the simplify input, hatted) subspaces times the free metric (12
and 6 independent cycles, of which each pass resolves one per product), the
Levi-Civita tensor ``epsilon(mu, nu, p0, p1)``, two subspace vectors embedded
on ``mu`` and ``nu`` and, for the simplify input only, the closed Dirac trace
``tr[gamma^mu gamma^nu]``.

- ``simplify``: 200 settled summands (hatted invariants on every second one)
  and five active products; mixed barred/hatted embedded vectors.
- ``projection``: 320 settled summands (hatted invariants on every eighth one,
  which the physical projection drops) and four active products without hatted
  cycles or a trace; barred embedded vectors.

The construction is the ``bmhv-settled-summands`` case of GammaLoop PR #456's
``benchmarks/performance/idenso_sample.rs`` (``SettledSummands``), written as
text in the driver's namespace ``idenso_tensor_reduction::``. The committed
fixtures are the outputs of the two modes, byte for byte.
"""

import sys

N = "idenso_tensor_reduction"
FULL = f"{N}::d"
BAR = f"spenso::slice({N}::d,0,4)"
HAT = f"spenso::slice({N}::d,4,{N}::dh)"

SIMPLIFY_SETTLED = 200
PROJECTION_SETTLED = 320
# Independent embedding contractions of the longest active product.
ACTIVE_CONTRACTIONS = 12
VECTORS = 6
# Weights are distinct monomials, so at most 2^COUPLINGS summands.
COUPLINGS = 9


def weight(family, index):
    return f"{N}::{family}{index}"


def slot(space, index):
    return f"spenso::mink({space},{N}::{index})"


def metric(space, left, right):
    return f"spenso::g({slot(space, left)},{slot(space, right)})"


def vector(space, n, index=None):
    """The compact vector ``p{n}`` in ``space``, on a slot if ``index`` is given."""
    port = f"spenso::mink({space})" if index is None else slot(space, index)
    return f"{N}::p{n % VECTORS}({port})"


def product(space, left, right):
    return f"spenso::g({vector(space, left)},{vector(space, right)})"


def embedding(space, full, sub):
    return f"spenso::Π({slot(FULL, full)},{slot(space, sub)})"


def free_metric():
    return metric(FULL, "mu", "nu")


def settled(count, hatted_every):
    """Distinct weighted products of invariants with the free full metric or two
    full vectors. Every ``hatted_every``-th summand also has hatted invariants."""
    for i in range(count):
        factors = [str(2 * i + 1)]
        factors += [weight("c", bit) for bit in range(COUPLINGS) if i >> bit & 1]
        factors += [
            product(BAR, i, i // VECTORS),
            product(BAR, i + 1, i + 2),
            product(BAR, i + 3, i + 5),
        ]
        if i % hatted_every == 0:
            factors += [product(HAT, i, i + 1), product(HAT, i + 2, i + 4)]
        if i % 3 == 0:
            factors.append(free_metric())
        else:
            factors += [vector(FULL, i, "mu"), vector(FULL, i // VECTORS, "nu")]
        yield "*".join(factors)


def cycles(family, count, hatted):
    """``count`` independent closed cycles ``Π(a, x) Π(a, y) g(x, y)`` times the
    free full metric, one of which each pass starts to contract."""
    factors = [free_metric()]
    for i in range(count):
        space = HAT if hatted and i % 2 == 1 else BAR
        full, left, right = (f"{family}_{label}{i}" for label in "axy")
        factors += [
            embedding(space, full, left),
            embedding(space, full, right),
            metric(space, left, right),
        ]
    return "*".join(factors)


def full_epsilon():
    """The Levi-Civita tensor on both free indices and two full vectors."""
    arguments = [slot(FULL, "mu"), slot(FULL, "nu"), vector(FULL, 0), vector(FULL, 1)]
    return f"spenso::epsilon({','.join(arguments)})"


def embedded_vectors(family, left, right):
    """Vectors of the subspaces ``left`` and ``right`` embedded on the free indices."""
    x, y = f"{family}_x", f"{family}_y"
    return "*".join(
        [embedding(left, "mu", x), vector(left, 2, x), embedding(right, "nu", y), vector(right, 3, y)]
    )


def trace():
    """``tr[gamma^mu gamma^nu]`` as the compact cyclic trace of ``trace!``."""
    factors = ",".join(f"spenso::gamma(spenso::in,spenso::out,{slot(FULL, index)})" for index in ("mu", "nu"))
    return f"spenso::trace(spenso::bis(4),spenso::cyclic({factors}))"


def total(settled_terms, active):
    return "+".join(list(settled_terms) + [f"{weight('w', k)}*{term}" for k, term in enumerate(active)])


def simplify_input():
    active = [
        cycles("long", ACTIVE_CONTRACTIONS, True),
        cycles("short", ACTIVE_CONTRACTIONS // 2, True),
        trace(),
        full_epsilon(),
        embedded_vectors("mixed", BAR, HAT),
    ]
    return total(settled(SIMPLIFY_SETTLED, 2), active)


def projection_input():
    """The projection refuses open hatted dummies and drops hatted external
    vectors, so one summand in eight checks that rule and the others survive."""
    active = [
        cycles("long", ACTIVE_CONTRACTIONS, False),
        cycles("short", ACTIVE_CONTRACTIONS // 2, False),
        full_epsilon(),
        embedded_vectors("barred", BAR, BAR),
    ]
    return total(settled(PROJECTION_SETTLED, 8), active)


def main():
    modes = {"simplify": simplify_input, "projection": projection_input}
    if len(sys.argv) != 2 or sys.argv[1] not in modes:
        sys.exit(f"usage: {sys.argv[0]} {{{'|'.join(modes)}}}")
    print(modes[sys.argv[1]]())


if __name__ == "__main__":
    main()
