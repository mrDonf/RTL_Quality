"""Static timing analysis on a TimingGraph (late/setup analysis only)."""

from __future__ import annotations

import fnmatch
import heapq
from dataclasses import dataclass, field

from .graph import MAX, TREE, EndPoint, StartPoint, TimingGraph

NEG = float("-inf")
POS = float("inf")


@dataclass
class EndpointResult:
    ep: EndPoint
    arrival: float
    required: float
    slack: float
    start: StartPoint | None
    edges: list                     # edge ids along the critical path (start -> end)
    cdc: bool = False
    note: str = ""


@dataclass
class Exceptions:
    false_paths: list = field(default_factory=list)    # [{"from": pat, "to": pat}]
    multicycle: list = field(default_factory=list)     # [{"from": pat, "to": pat, "cycles": n}]
    disable_cells: list = field(default_factory=list)  # [pattern on cell name or 'file:line']

    def empty(self) -> bool:
        return not (self.false_paths or self.multicycle or self.disable_cells)


def _match(pat: str | None, *names: str) -> bool:
    if not pat or pat == "*":
        return True
    return any(fnmatch.fnmatchcase(n, pat) for n in names if n)


def huffman(items: list, g: float, k: int = 2):
    """Arrival-time-aware k-ary tree decomposition (k = gate fan-in, 2 for 2-input gates).

    items: [(t, key)] -> (root_time, {key: depth}).  Repeatedly merges the k earliest
    signals into one node (t = max + g); optimal for max-plus delay (Huffman-like)."""
    k = max(2, int(k))
    n = len(items)
    heap = [(t, i) for i, (t, _) in enumerate(items)]
    # pad so that every merge is full: (n - 1) % (k - 1) == 0
    pad = 0
    if k > 2 and n > 1:
        r = (n - 1) % (k - 1)
        pad = 0 if r == 0 else (k - 1) - r
    for j in range(pad):
        heap.append((float("-inf"), n + j))
    heapq.heapify(heap)
    parent = [-1] * (2 * (n + pad) + 2)
    nid = n + pad
    while len(heap) > 1:
        grp = [heapq.heappop(heap) for _ in range(min(k, len(heap)))]
        t = max(x[0] for x in grp) + g
        for _, a in grp:
            parent[a] = nid
        heapq.heappush(heap, (t, nid))
        nid += 1
    root_t = heap[0][0]
    depth = {}
    for i, (_, key) in enumerate(items):
        d, x = 0, i
        while parent[x] != -1:
            x = parent[x]
            d += 1
        depth[key] = d
    return root_t, depth


class STA:
    def __init__(self, g: TimingGraph, tech, netlist=None):
        self.g = g
        self.tech = tech
        self.nl = netlist
        n, m = g.n, g.m
        self.in_e = [[] for _ in range(n)]
        self.out_e = [[] for _ in range(n)]
        for e in range(m):
            self.in_e[g.e_dst[e]].append(e)
            self.out_e[g.e_src[e]].append(e)
        self.disabled = bytearray(m)
        self.ed, self.tg = g.scaled(getattr(tech, "class_scale_list", None) or [1.0] * 6)
        self.loops: list[list[int]] = []
        self.order = self._topo()
        self.start_of = {sp.node: sp for sp in g.starts}

    # ------------------------------------------------------------ ordering
    def _topo(self) -> list:
        g = self.g
        n = g.n
        indeg = [0] * n
        for e in range(g.m):
            indeg[g.e_dst[e]] += 1
        order = []
        done = bytearray(n)
        stack = [v for v in range(n) if indeg[v] == 0]
        while True:
            while stack:
                v = stack.pop()
                order.append(v)
                done[v] = 1
                for e in self.out_e[v]:
                    if self.disabled[e]:
                        continue
                    w = g.e_dst[e]
                    indeg[w] -= 1
                    if indeg[w] == 0:
                        stack.append(w)
            if len(order) == n:
                return order
            # combinational loop(s): find SCCs among remaining nodes and cut one node per SCC
            sccs = self._sccs(done)
            cut_any = False
            for comp in sccs:
                if len(comp) == 1:
                    v = comp[0]
                    if not any(g.e_src[e] == v for e in self.in_e[v]):
                        continue
                self.loops.append(comp)
                cset = set(comp)
                # cut at the node with the most in-loop predecessors (removes most edges)
                v = max(comp, key=lambda x: sum(1 for e in self.in_e[x] if g.e_src[e] in cset))
                for e in self.in_e[v]:
                    if not self.disabled[e] and not done[g.e_src[e]]:
                        self.disabled[e] = 1
                        indeg[v] -= 1
                if indeg[v] == 0:
                    stack.append(v)
                cut_any = True
            if not cut_any:  # should not happen; fall back to forcing a node
                v = next(x for x in range(n) if not done[x])
                for e in self.in_e[v]:
                    if not done[g.e_src[e]]:
                        self.disabled[e] = 1
                indeg[v] = 0
                stack.append(v)

    def _sccs(self, done) -> list:
        g = self.g
        n = g.n
        index = [-1] * n
        low = [0] * n
        onstack = bytearray(n)
        st = []
        out = []
        idx = 0
        for s in range(n):
            if done[s] or index[s] != -1:
                continue
            work = [(s, 0)]
            index[s] = low[s] = idx
            idx += 1
            st.append(s)
            onstack[s] = 1
            while work:
                v, pi = work[-1]
                oe = self.out_e[v]
                advanced = False
                while pi < len(oe):
                    e = oe[pi]
                    pi += 1
                    if self.disabled[e]:
                        continue
                    w = g.e_dst[e]
                    if done[w]:
                        continue
                    if index[w] == -1:
                        work[-1] = (v, pi)
                        index[w] = low[w] = idx
                        idx += 1
                        st.append(w)
                        onstack[w] = 1
                        work.append((w, 0))
                        advanced = True
                        break
                    elif onstack[w]:
                        low[v] = min(low[v], index[w])
                if advanced:
                    continue
                work.pop()
                if work:
                    u = work[-1][0]
                    low[u] = min(low[u], low[v])
                if low[v] == index[v]:
                    comp = []
                    while True:
                        w = st.pop()
                        onstack[w] = 0
                        comp.append(w)
                        if w == v:
                            break
                    out.append(comp)
        return out

    # --------------------------------------------------------- propagation
    def propagate(self, starts: list[StartPoint], extra_disabled: set | None = None):
        g = self.g
        n = g.n
        arr = [NEG] * n
        pe = [-1] * n
        eff = list(self.ed)
        for sp in starts:
            if sp.arrival > arr[sp.node]:
                arr[sp.node] = sp.arrival
        dis = self.disabled
        esrc, ed = g.e_src, self.ed
        kind, tg = g.kind, self.tg
        for v in self.order:
            ins = self.in_e[v]
            if not ins:
                continue
            if kind[v] == MAX:
                best, be = arr[v], pe[v]
                for e in ins:
                    if dis[e] or (extra_disabled and e in extra_disabled):
                        continue
                    a = arr[esrc[e]]
                    if a == NEG:
                        continue
                    t = a + ed[e]
                    if t > best:
                        best, be = t, e
                arr[v], pe[v] = best, be
            else:
                items = []
                for e in ins:
                    if dis[e] or (extra_disabled and e in extra_disabled):
                        continue
                    a = arr[esrc[e]]
                    if a == NEG:
                        continue
                    items.append((a + ed[e], e))
                if not items:
                    continue
                if len(items) == 1:
                    t, e = items[0]
                    if t > arr[v]:
                        arr[v], pe[v] = t, e
                    continue
                root, depth = huffman(items, tg[v], g.tree_k[v] if g.tree_k else 2)
                best_e, best_t = -1, NEG
                for t, e in items:
                    eff[e] = ed[e] + depth[e] * tg[v]
                    tt = t + depth[e] * tg[v]
                    if tt > best_t:
                        best_t, best_e = tt, e
                if root > arr[v]:
                    arr[v], pe[v] = root, best_e
        return arr, pe, eff

    def trace(self, node: int, pe: list) -> tuple[list, int]:
        edges = []
        v = node
        seen = 0
        while pe[v] != -1 and seen < 1_000_000:
            e = pe[v]
            edges.append(e)
            v = self.g.e_src[e]
            seen += 1
        edges.reverse()
        return edges, v

    # ------------------------------------------------------------ analysis
    def _capture_time(self, ep: EndPoint, sp: StartPoint | None) -> tuple[float, bool]:
        tech = self.tech
        domains = self.domains
        cap_dom = ep.domain or (domains[0] if domains else None)
        Tc = tech.period_for(cap_dom)
        cdc = False
        if sp is not None and sp.domain and cap_dom and sp.domain != cap_dom:
            cdc = True
        lphase = sp.phase if (sp is not None and sp.domain) else 0.0
        frac = (ep.phase - lphase) % 1.0
        if frac <= 1e-9:
            frac = 1.0
        return Tc * frac - ep.setup - tech.uncertainty, cdc

    def analyze(self, exc: Exceptions | None = None, annotate: bool = True) -> dict:
        g = self.g
        exc = exc or Exceptions()
        self.domains = sorted({sp.domain for sp in g.starts if sp.domain} |
                              {ep.domain for ep in g.ends if ep.domain})
        extra_dis = set()
        if exc.disable_cells and self.nl is not None:
            for e in range(g.m):
                c = g.e_cell[e]
                if c < 0:
                    continue
                cell = self.nl.cells[c]
                names = [cell.name, cell.pretty_name] + [f"{f}:{l}" for f, l0, l1 in cell.src for l in range(l0, l1 + 1)]
                names += [f"{f.replace(chr(92), '/').split('/')[-1]}:{l}" for f, l0, l1 in cell.src for l in range(l0, l1 + 1)]
                if any(_match(p, *names) for p in exc.disable_cells):
                    extra_dis.add(e)

        # runs: one per launching domain (+inputs) when several clocks exist
        runs = []
        if len(self.domains) <= 1:
            runs.append(("*", list(g.starts)))
        else:
            for d in self.domains:
                runs.append((d, [sp for sp in g.starts if sp.domain == d]))
            runs.append(("<inputs>", [sp for sp in g.starts if not sp.domain]))

        results: dict[int, EndpointResult] = {}
        cdc_paths: list[EndpointResult] = []
        main_state = None
        for rname, sts in runs:
            if not sts:
                continue
            arr, pe, eff = self.propagate(sts, extra_dis)
            if rname == "*":
                main_state = (arr, pe, eff)
            self._collect(arr, pe, results, cdc_paths, rname)
        # timing exceptions (false paths / multicycle) - recompute affected endpoints
        if exc.false_paths or exc.multicycle:
            self._apply_exceptions(exc, results, extra_dis)
        if main_state is None:
            # several clock domains: one combined propagation for line annotation
            main_state = self.propagate(list(g.starts), extra_dis)
        arr, pe, eff = main_state
        req = self._required(results, eff, extra_dis) if annotate else None
        return {
            "endpoints": sorted(results.values(), key=lambda r: r.slack),
            "cdc": sorted(cdc_paths, key=lambda r: r.slack),
            "arr": arr, "req": req, "eff": eff,
            "loops": self.loops, "domains": self.domains,
        }

    def _collect(self, arr, pe, results, cdc_paths, rname, filt=None, mc_cycles=1, note=""):
        for i, ep in enumerate(self.g.ends):
            if filt is not None and i not in filt:
                continue
            a = arr[ep.node]
            if a == NEG:
                continue
            edges, s = self.trace(ep.node, pe)
            sp = self.start_of.get(s)
            reqd, cdc = self._capture_time(ep, sp)
            if mc_cycles > 1:
                reqd += (mc_cycles - 1) * self.tech.period_for(ep.domain or (self.domains[0] if self.domains else None))
            r = EndpointResult(ep, a, reqd, reqd - a, sp, edges, cdc, note)
            if cdc:
                cdc_paths.append(r)
                continue
            cur = results.get(i)
            if cur is None or r.slack < cur.slack:
                results[i] = r

    def _apply_exceptions(self, exc: Exceptions, results: dict, extra_dis: set) -> None:
        g = self.g
        rules = [("fp", r.get("from"), r.get("to"), 1) for r in exc.false_paths] + \
                [("mc", r.get("from"), r.get("to"), int(r.get("cycles", 2))) for r in exc.multicycle]

        def sp_match(sp, pat):
            return _match(pat, sp.signal, sp.group)

        def ep_match(ep, pat):
            return _match(pat, ep.signal, ep.group)

        for kind, fpat, tpat, cyc in rules:
            affected = {i for i, ep in enumerate(g.ends) if ep_match(ep, tpat)}
            if not affected:
                continue
            others = [sp for sp in g.starts if not sp_match(sp, fpat)]
            matched = [sp for sp in g.starts if sp_match(sp, fpat)]
            for i in affected:
                results.pop(i, None)
            tmp: dict = {}
            cdc_dummy: list = []
            if others:
                arr, pe, _ = self.propagate(others, extra_dis)
                self._collect(arr, pe, tmp, cdc_dummy, "exc", affected)
            if kind == "mc" and matched:
                arr, pe, _ = self.propagate(matched, extra_dis)
                tmp2: dict = {}
                self._collect(arr, pe, tmp2, cdc_dummy, "mc", affected, mc_cycles=cyc,
                              note=f"multicycle {cyc}")
                for i, r in tmp2.items():
                    if i not in tmp or r.slack < tmp[i].slack:
                        tmp[i] = r
            for i, r in tmp.items():
                if not r.note:
                    r.note = "exception applied" if kind == "fp" else r.note
                results[i] = r

    def _required(self, results: dict, eff: list, extra_dis: set) -> list:
        g = self.g
        req = [POS] * g.n
        for i, r in results.items():
            v = r.ep.node
            if r.required < req[v]:
                req[v] = r.required
        dis = self.disabled
        for v in reversed(self.order):
            best = req[v]
            for e in self.out_e[v]:
                if dis[e] or e in extra_dis:
                    continue
                rv = req[g.e_dst[e]]
                if rv == POS:
                    continue
                t = rv - eff[e]
                if t < best:
                    best = t
            req[v] = best
        return req
