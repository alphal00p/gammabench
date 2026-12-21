"""Write the synthetic BMHV fixture ``bmhv-separate-dirac-words.expr``.

Usage: ``python generate_bmhv_separate_words.py [SUMMANDS] > bmhv-separate-dirac-words.expr``

The expression is a flat sum of fermion-loop x open-line summands written as
separate Dirac matrices with explicit spinor indices, as a GammaLoop
vertex-and-propagator numerator is before chain collection, in the BMHV
spaces of ``d`` (full ``mink(d)``), ``slice(d, 0, 4)`` (barred) and
``slice(d, 4, dh)`` (hatted). Even summands close an eight-matrix loop
(six gammas, ``P-`` and ``gamma5``) and attach a four-matrix open line
through a full metric ``g``; odd summands close a nine-matrix loop (eight
gammas, one internal full pair and ``P+``) and attach their open line (with
``gamma5``) through a barred projection ``Π``. Each summand has its own spinor
and Lorentz dummy labels and its own choice of compact momenta (full ``Q``,
barred ``P``, hatted ``K``), so the summands repeat two Dirac word templates
under distinct dummy, loop-to-line and vector labels. ``c(s)`` is an opaque
scalar coefficient per summand.

The committed fixture is the output for 16 summands, byte for byte.
"""

import sys

N = "idenso_tensor_reduction"
FULL = f"{N}::d"
BAR = f"spenso::slice({N}::d,0,4)"
HAT = f"spenso::slice({N}::d,4,{N}::dh)"
I = f"spenso::bis(4,{N}::hedge(0))"
J = f"spenso::bis(4,{N}::hedge(1))"


def mink(space, index=None):
    return f"spenso::mink({space})" if index is None else f"spenso::mink({space},{index})"


def vector(head, label, space):
    return f"{N}::{head}({label},{mink(space)})"


class Summand:
    def __init__(self, s):
        self.s = s

    def spin(self, k):
        return f"spenso::bis(4,{N}::edge({self.s},{k}))"

    def lorentz(self, k):
        return f"{N}::dummy({self.s},{k})"


def gamma(a, b, port):
    return f"spenso::gamma({a},{b},{port})"


def chiral(head, a, b):
    return f"spenso::{head}({a},{b})"


def loop(word, spin):
    """Close ``word`` (a list of (kind, payload)) on the spinor labels ``spin``."""
    n = len(word)
    factors = []
    for k, (kind, payload) in enumerate(word):
        a, b = spin(k), spin((k + 1) % n)
        factors.append(gamma(a, b, payload) if kind == "g" else chiral(payload, a, b))
    return factors


def line(word, spin, offset):
    """An open line from I to J through internal labels ``spin(offset + k)``."""
    n = len(word)
    factors = []
    for k, (kind, payload) in enumerate(word):
        a = I if k == 0 else spin(offset + k)
        b = J if k == n - 1 else spin(offset + k + 1)
        factors.append(gamma(a, b, payload) if kind == "g" else chiral(payload, a, b))
    return factors


def summand(s):
    t = Summand(s)
    # Momenta: full loop/edge momenta Q, four-dimensional external momenta P,
    # hatted loop momenta K; assignments repeat every 4 summands (K every 2)
    # while per-summand dummy/spinor labels stay distinct across all 16 summands.
    e = [1 + (s + r) % 4 for r in range(3)]
    q1, q2 = vector("Q", e[0], FULL), vector("Q", 4 + e[1], FULL)
    q3 = vector("Q", 8 + e[2], FULL)
    p = vector("P", e[2], BAR)
    khat = vector("K", s % 2, HAT)
    a, b, c, x, a2 = (t.lorentz(k) for k in range(5))
    if s % 2 == 0:
        # tr[g^a q1 P- g^b p g5 khat q3] <I| g^a2 q2 P+ g^b |J> g(a, a2)
        closed = [("g", mink(FULL, a)), ("g", q1), ("c", "projm"), ("g", mink(FULL, b)),
                  ("g", p), ("c", "gamma5"), ("g", khat), ("g", q3)]
        opened = [("g", mink(FULL, a2)), ("g", q2), ("c", "projp"), ("g", mink(FULL, b))]
        extra = [f"spenso::g({mink(FULL, a)},{mink(FULL, a2)})"]
    else:
        # tr[gbar^x q1 g^c q2 g_c g^b P+ khat p] Pi(a, x) <I| g^a q3 g5 g^b |J>
        closed = [("g", mink(BAR, x)), ("g", q1), ("g", mink(FULL, c)), ("g", q2),
                  ("g", mink(FULL, c)), ("g", mink(FULL, b)), ("c", "projp"), ("g", khat),
                  ("g", p)]
        opened = [("g", mink(FULL, a)), ("g", q3), ("c", "gamma5"), ("g", mink(FULL, b))]
        extra = [f"spenso::Π({mink(FULL, a)},{mink(BAR, x)})"]
    factors = [f"{N}::c({s})"] + loop(closed, t.spin) + line(opened, t.spin, len(closed)) + extra
    return "*".join(factors)


def main():
    summands = int(sys.argv[1]) if len(sys.argv) > 1 else 16
    print("+".join(summand(s) for s in range(summands)))


if __name__ == "__main__":
    main()
