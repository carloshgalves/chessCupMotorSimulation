"""Exact maximum-weight matching in a general graph (Edmonds' blossom, O(n³)).

Weights are Python integers of any size, so a list of priorities can be packed
into a single weight without rounding.
"""
from __future__ import annotations

from collections import deque


def max_weight_matching(weights: list[list[int]]) -> list[int | None]:
    """Partner of each vertex. ``weights`` is symmetric; 0 means no edge."""
    n = len(weights)
    if n == 0:
        return []
    size = 2 * n + 2
    gu = [[u] * size for u in range(size)]
    gv = [list(range(size)) for _ in range(size)]
    gw = [[0] * size for _ in range(size)]
    top = 0
    for i, row in enumerate(weights, 1):
        for j, value in enumerate(row, 1):
            if i != j:
                gw[i][j] = value
                top = max(top, value)
    # Everything is doubled once so every dual step below stays an integer.
    lab = [top if 1 <= u <= n else 0 for u in range(size)]
    match, slack, pa, vis = [0] * size, [0] * size, [0] * size, [0] * size
    st = [u if u <= n else 0 for u in range(size)]
    side = [-1] * size
    flo: list[list[int]] = [[] for _ in range(size)]
    flo_from = [[0] * (n + 1) for _ in range(size)]
    for u in range(1, n + 1):
        flo_from[u][u] = u
    queue: deque[int] = deque()
    nx, stamp = n, 0

    def delta(u: int, v: int) -> int:
        a, b = gu[u][v], gv[u][v]
        return lab[a] + lab[b] - 2 * gw[a][b]

    def update_slack(u: int, x: int) -> None:
        if not slack[x] or delta(u, x) < delta(slack[x], x):
            slack[x] = u

    def set_slack(x: int) -> None:
        slack[x] = 0
        for u in range(1, n + 1):
            if gw[u][x] > 0 and st[u] != x and side[st[u]] == 0:
                update_slack(u, x)

    def push(x: int) -> None:
        if x <= n:
            queue.append(x)
        else:
            for item in flo[x]:
                push(item)

    def set_st(x: int, b: int) -> None:
        st[x] = b
        if x > n:
            for item in flo[x]:
                set_st(item, b)

    def position(b: int, xr: int) -> int:
        pr = flo[b].index(xr)
        if pr % 2:
            flo[b][1:] = flo[b][:0:-1]
            return len(flo[b]) - pr
        return pr

    def set_match(u: int, v: int) -> None:
        match[u] = gv[u][v]
        if u <= n:
            return
        xr = flo_from[u][gu[u][v]]
        pr = position(u, xr)
        for i in range(pr):
            set_match(flo[u][i], flo[u][i ^ 1])
        set_match(xr, v)
        flo[u] = flo[u][pr:] + flo[u][:pr]

    def augment(u: int, v: int) -> None:
        while True:
            following = st[match[u]]
            set_match(u, v)
            if not following:
                return
            set_match(following, st[pa[following]])
            u, v = st[pa[following]], following

    def ancestor(u: int, v: int) -> int:
        nonlocal stamp
        stamp += 1
        while u or v:
            if u:
                if vis[u] == stamp:
                    return u
                vis[u] = stamp
                u = st[match[u]]
                if u:
                    u = st[pa[u]]
            u, v = v, u
        return 0

    def add_blossom(u: int, lca: int, v: int) -> None:
        nonlocal nx
        b = n + 1
        while b <= nx and st[b]:
            b += 1
        nx = max(nx, b)
        lab[b], side[b], match[b] = 0, 0, match[lca]
        flo[b] = [lca]
        for start in (u, v):
            x = start
            while x != lca:
                y = st[match[x]]
                flo[b] += [x, y]
                push(y)
                x = st[pa[y]]
            if start == u:
                flo[b][1:] = flo[b][:0:-1]
        set_st(b, b)
        for x in range(1, nx + 1):
            gw[b][x] = gw[x][b] = 0
        flo_from[b] = [0] * (n + 1)
        for xs in flo[b]:
            for x in range(1, nx + 1):
                if gw[b][x] == 0 or delta(xs, x) < delta(b, x):
                    gu[b][x], gv[b][x], gw[b][x] = gu[xs][x], gv[xs][x], gw[xs][x]
                    gu[x][b], gv[x][b], gw[x][b] = gu[x][xs], gv[x][xs], gw[x][xs]
            for x in range(1, n + 1):
                if flo_from[xs][x]:
                    flo_from[b][x] = xs
        set_slack(b)

    def expand(b: int) -> None:
        for item in flo[b]:
            set_st(item, item)
        xr = flo_from[b][gu[b][pa[b]]]
        pr = position(b, xr)
        for i in range(0, pr, 2):
            xs, xns = flo[b][i], flo[b][i + 1]
            pa[xs] = gu[xns][xs]
            side[xs], side[xns] = 1, 0
            slack[xs] = 0
            set_slack(xns)
            push(xns)
        side[xr], pa[xr] = 1, pa[b]
        for xs in flo[b][pr + 1:]:
            side[xs] = -1
            set_slack(xs)
        st[b] = 0

    def found(a: int, b: int) -> bool:
        u, v = st[a], st[b]
        if side[v] == -1:
            pa[v], side[v] = a, 1
            nu = st[match[v]]
            slack[v] = slack[nu] = 0
            side[nu] = 0
            push(nu)
        elif side[v] == 0:
            lca = ancestor(u, v)
            if not lca:
                augment(u, v)
                augment(v, u)
                return True
            add_blossom(u, lca, v)
        return False

    def phase() -> bool:
        for x in range(1, nx + 1):
            side[x], slack[x] = -1, 0
        queue.clear()
        for x in range(1, nx + 1):
            if st[x] == x and not match[x]:
                pa[x], side[x] = 0, 0
                push(x)
        if not queue:
            return False
        while True:
            while queue:
                u = queue.popleft()
                if side[st[u]] == 1:
                    continue
                for v in range(1, n + 1):
                    if gw[u][v] > 0 and st[u] != st[v]:
                        if lab[u] + lab[v] == 2 * gw[u][v]:
                            if found(u, v):
                                return True
                        else:
                            update_slack(u, st[v])
            steps = [lab[b] // 2 for b in range(n + 1, nx + 1)
                     if st[b] == b and side[b] == 1]
            for x in range(1, nx + 1):
                if st[x] == x and slack[x]:
                    if side[x] == -1:
                        steps.append(delta(slack[x], x))
                    elif side[x] == 0:
                        steps.append(delta(slack[x], x) // 2)
            low = min(lab[u] for u in range(1, n + 1) if side[st[u]] == 0)
            d = min(steps, default=low)
            if low <= d:
                return False
            for u in range(1, n + 1):
                if side[st[u]] == 0:
                    lab[u] -= d
                elif side[st[u]] == 1:
                    lab[u] += d
            for b in range(n + 1, nx + 1):
                if st[b] == b:
                    if side[b] == 0:
                        lab[b] += 2 * d
                    elif side[b] == 1:
                        lab[b] -= 2 * d
            queue.clear()
            for x in range(1, nx + 1):
                if (st[x] == x and slack[x] and st[slack[x]] != x and
                        delta(slack[x], x) == 0):
                    if found(gu[slack[x]][x], gv[slack[x]][x]):
                        return True
            for b in range(n + 1, nx + 1):
                if st[b] == b and side[b] == 1 and lab[b] == 0:
                    expand(b)

    while phase():
        pass
    return [match[u] - 1 if match[u] else None for u in range(1, n + 1)]
