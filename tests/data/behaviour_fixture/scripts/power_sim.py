#!/usr/bin/env python3
"""Power of a two-group t-test by simulation. Reads no file: the numbers
come from the seed and the arguments."""
import argparse
import random
import statistics

parser = argparse.ArgumentParser()
parser.add_argument("--n", type=int, default=3, help="samples per group")
parser.add_argument("--effect", type=float, default=1.5, help="difference of means, in SD")
parser.add_argument("--sims", type=int, default=2000)
parser.add_argument("--seed", type=int, default=1)
args = parser.parse_args()

# Two-sided 5% critical values of t for 2n - 2 degrees of freedom.
CRITICAL = {4: 2.776, 6: 2.447, 8: 2.306, 10: 2.228, 12: 2.179, 14: 2.145, 16: 2.120, 18: 2.101}
df = 2 * args.n - 2
if df not in CRITICAL:
    parser.error(f"--n {args.n} is not in the table this script carries (2 to 10)")
rng = random.Random(args.seed)
hits = 0
for _ in range(args.sims):
    a = [rng.gauss(0, 1) for _ in range(args.n)]
    b = [rng.gauss(args.effect, 1) for _ in range(args.n)]
    pooled = ((statistics.variance(a) + statistics.variance(b)) / 2) ** 0.5
    t = (statistics.mean(b) - statistics.mean(a)) / (pooled * (2 / args.n) ** 0.5)
    hits += abs(t) > CRITICAL[df]
print(f"power {hits / args.sims:.3f} at n = {args.n} per group, effect {args.effect} SD "
      f"({args.sims} simulations, seed {args.seed})")
