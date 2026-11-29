"""Pure-Python histogram quantile (L1) GBDT with deterministic stochastic subsampling.

Zero external dependencies so local verification, unit tests, and CI produce
identical deterministic outputs.
"""
from __future__ import annotations

import math
import random
from typing import Sequence


class _Leaf:
    __slots__ = ("value",)

    def __init__(self, value: float) -> None:
        self.value = value


class _Split:
    __slots__ = ("feat", "thr", "left", "right")

    def __init__(self, feat: int, thr: float, left, right) -> None:
        self.feat = feat
        self.thr = thr
        self.left = left
        self.right = right


def _eval_tree(node, row: Sequence[float]) -> float:
    while isinstance(node, _Split):
        node = node.left if row[node.feat] <= node.thr else node.right
    return node.value


def _quantile(vals: list[float], tau: float) -> float:
    if not vals:
        return 0.0
    s = sorted(vals)
    pos = max(0, min(len(s) - 1, int(tau * (len(s) - 1))))
    return float(s[pos])


class FastQuantileGBDT:
    def __init__(
        self,
        *,
        n_trees: int = 90,
        lr: float = 0.055,
        max_depth: int = 3,
        min_leaf: int = 50,
        n_bins: int = 16,
        tau: float = 0.5,
        subsample: float = 0.65,
        seed: int = 42,
    ) -> None:
        self.n_trees = n_trees
        self.lr = lr
        self.max_depth = max_depth
        self.min_leaf = min_leaf
        self.n_bins = n_bins
        self.tau = tau
        self.subsample = subsample
        self.seed = seed
        self.init_val = 0.0
        self.trees: list = []

    def fit(self, X: Sequence[Sequence[float]], y: Sequence[float]) -> "FastQuantileGBDT":
        n = len(X)
        if n == 0:
            raise ValueError("NFL_GBDT_EMPTY_TRAIN")
        n_feat = len(X[0])
        B = self.n_bins
        thrs: list[list[float]] = []
        bins: list[bytearray] = []

        for f in range(n_feat):
            col = sorted(float(row[f]) for row in X)
            t: list[float] = []
            for b in range(1, B):
                v = col[(b * n) // B]
                if not t or v > t[-1]:
                    t.append(v)
            thrs.append(t)
            bf = bytearray(n)
            nt = len(t)
            if nt > 0:
                for i in range(n):
                    x = float(X[i][f])
                    lo, hi = 0, nt
                    while lo < hi:
                        mid = (lo + hi) >> 1
                        if x <= t[mid]:
                            hi = mid
                        else:
                            lo = mid + 1
                    bf[i] = lo
            bins.append(bf)

        y_list = [float(v) for v in y]
        self.init_val = _quantile(y_list, self.tau)
        pred = [self.init_val] * n
        resid = [0.0] * n
        grad = [0.0] * n
        tau = self.tau
        tau_m1 = tau - 1.0
        min_leaf = self.min_leaf
        max_depth = self.max_depth
        lr = self.lr
        self.trees = []

        rng = random.Random(self.seed)
        sub_n = n if self.subsample >= 1.0 or n <= 1500 else max(1200, int(self.subsample * n))
        all_idx = list(range(n))

        def build(idxs: list[int], depth: int):
            n_all = len(idxs)
            if depth >= max_depth or n_all < min_leaf * 2:
                vals = [resid[i] for i in idxs]
                return _Leaf(_quantile(vals, tau))

            sum_all = 0.0
            for i in idxs:
                sum_all += grad[i]
            base_score = (sum_all * sum_all) / n_all
            best_gain = 1e-9
            best_feat = -1
            best_bin = -1

            for f in range(n_feat):
                tf = thrs[f]
                n_b = len(tf) + 1
                if n_b < 2:
                    continue
                bf = bins[f]
                cnt = [0] * n_b
                sum_g = [0.0] * n_b
                for i in idxs:
                    b = bf[i]
                    cnt[b] += 1
                    sum_g[b] += grad[i]
                n_l = 0
                sum_l = 0.0
                for b in range(n_b - 1):
                    n_l += cnt[b]
                    sum_l += sum_g[b]
                    if n_l < min_leaf:
                        continue
                    n_r = n_all - n_l
                    if n_r < min_leaf:
                        break
                    sum_r = sum_all - sum_l
                    gain = (sum_l * sum_l) / n_l + (sum_r * sum_r) / n_r - base_score
                    if gain > best_gain:
                        best_gain = gain
                        best_feat = f
                        best_bin = b

            if best_feat == -1:
                vals = [resid[i] for i in idxs]
                return _Leaf(_quantile(vals, tau))

            bf = bins[best_feat]
            left_idx = [i for i in idxs if bf[i] <= best_bin]
            right_idx = [i for i in idxs if bf[i] > best_bin]
            return _Split(
                best_feat,
                thrs[best_feat][best_bin],
                build(left_idx, depth + 1),
                build(right_idx, depth + 1),
            )

        for _ in range(self.n_trees):
            if sub_n < n:
                idxs = rng.sample(all_idx, sub_n)
            else:
                idxs = list(all_idx)
            for i in range(n):
                r = y_list[i] - pred[i]
                resid[i] = r
                grad[i] = tau if r > 0.0 else (tau_m1 if r < 0.0 else 0.0)
            tree = build(idxs, 0)
            self.trees.append(tree)
            for i in range(n):
                pred[i] += lr * _eval_tree(tree, X[i])
        return self

    def predict_one(self, row: Sequence[float]) -> float:
        p = self.init_val
        lr = self.lr
        for t in self.trees:
            p += lr * _eval_tree(t, row)
        if not math.isfinite(p):
            raise ValueError("NFL_GBDT_NONFINITE_PREDICTION")
        return max(0.0, p)

    def predict(self, rows: Sequence[Sequence[float]]) -> list[float]:
        return [self.predict_one(r) for r in rows]
