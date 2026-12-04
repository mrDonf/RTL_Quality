"""Static timing analysis on a TimingGraph (late/setup analysis only)."""

from __future__ import annotations

import heapq
import re
from collections import defaultdict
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
    cycles: int = 1                 # multicycle factor applied to this endpoint's required time
    delays: list = field(default_factory=list)   # effective delay of each edge in `edges`
    frac: float = 1.0               # fraction of the capture period (launch/capture edge offset)

    @property
    def window(self) -> float:
        """Number of capture periods available to the path (frac + cycles - 1)."""
        return self.frac + self.cycles - 1


@dataclass
class Exceptions:
    false_paths: list = field(default_factory=list)    # [{"from": pat, "to": pat}]
    multicycle: list = field(default_factory=list)     # [{"from": pat, "to": pat, "cycles": n}]
    disable_cells: list = field(default_factory=list)  # [pattern on cell name or 'file:line']

    def empty(self) -> bool:
        return not (self.false_paths or self.multicycle or self.disable_cells)


# ------------------------------------------------------------------ name patterns
# Signal patterns are globs on bit names such as ``q[3]`` or ``u_core.acc[15]``:
#   *  any string        ?  one character        {a,b}  alternatives        a|b  alternatives
#   name[7:0]            bits 0..7 of name (also name[0:7])
#   [ and ] are literal characters (bit selects), unlike fnmatch character classes.
_RX_CACHE: dict = {}
_RANGE_RE = re.compile(r"^(.*)\[(\d+):(\d+)\]$")
_BIT_RE = re.compile(r"^(.*)\[(\d+)\]$")


def _split_top(s: str, sep: str) -> list:
    """Split on `sep` outside {...}."""
    out, depth, cur = [], 0, []
    for ch in s:
        if ch == "{":
            depth += 1
        elif ch == "}":
            depth = max(0, depth - 1)
        if ch == sep and depth == 0:
            out.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
    out.append("".join(cur))
    return out


def _glob_rx(pat: str) -> str:
    out, i, n = [], 0, len(pat)
    while i < n:
        ch = pat[i]
        if ch == "*":
            out.append(".*")
        elif ch == "?":
            out.append(".")
        elif ch == "\\" and i + 1 < n:
            i += 1
            out.append(re.escape(pat[i]))
        elif ch == "{":
            depth, j = 0, i
            while j < n:
                if pat[j] == "{":
                    depth += 1
                elif pat[j] == "}":
                    depth -= 1
                    if depth == 0:
                        break
                j += 1
            if j < n:
                alts = _split_top(pat[i + 1:j], ",")
                out.append("(?:" + "|".join(_glob_rx(a) for a in alts) + ")")
                i = j
            else:
                out.append(re.escape(ch))
        else:
            out.append(re.escape(ch))
        i += 1
    return "".join(out)


def _compile(pat: str):
    rx = _RX_CACHE.get(pat)
    if rx is None:
        alts = []
        for a in _split_top(pat, "|"):
            a = a.strip()
            m = _RANGE_RE.match(a)
            if m:
                lo, hi = sorted((int(m.group(2)), int(m.group(3))))
                alts.append(("range", re.compile(_glob_rx(m.group(1)) + r"\Z", re.S), lo, hi))
            else:
                alts.append(("glob", re.compile(_glob_rx(a) + r"\Z", re.S), 0, 0))
        rx = _RX_CACHE[pat] = alts
    return rx


def match_name(pat, name: str) -> bool:
    """True if `name` matches the signal pattern `pat` (a string or a list of strings)."""
    if isinstance(pat, (list, tuple)):
        return any(match_name(p, name) for p in pat)
    for kind, rx, lo, hi in _compile(str(pat)):
        if kind == "glob":
            if rx.match(name):
                return True
        else:
            m = _BIT_RE.match(name)
            if m and lo <= int(m.group(2)) <= hi and rx.match(m.group(1)):
                return True
    return False


def _wild(pat) -> bool:
    return pat is None or pat == "*" or pat == "" or (isinstance(pat, (list, tuple)) and not pat)


def _match(pat, *names: str) -> bool:
    if _wild(pat):
        return True
    return any(match_name(pat, n) for n in names if n)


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
        sc = getattr(tech, "class_scale_list", None) or [1.0] * 8
        self.ed, self.tg = g.scaled(sc)
        self.wire_scale = sc[6] if len(sc) > 6 else 1.0
        self.load_scale = sc[7] if len(sc) > 7 else 1.0
        self.loops: list[list[int]] = []
        self.order = self._topo()
        self.start_of = {sp.node: sp for sp in g.starts}

    def start_arrival(self, sp) -> float:
        """Launch time of a startpoint (its wire and load parts scaled like the edges)."""
        return sp.arrival + sp.wire * self.wire_scale + sp.load * self.load_scale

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
    def forward_order(self, starts: list[StartPoint], extra_disabled: set | None = None) -> list:
        """Nodes reachable from `starts`, in topological order (to restrict a propagation to the
        fan-out cone of a few startpoints)."""
        g = self.g
        if getattr(self, "_pos", None) is None:
            self._pos = [0] * g.n
            for i, v in enumerate(self.order):
                self._pos[v] = i
        seen = bytearray(g.n)
        stack = []
        for sp in starts:
            if not seen[sp.node]:
                seen[sp.node] = 1
                stack.append(sp.node)
        nodes = list(stack)
        dis = self.disabled
        while stack:
            v = stack.pop()
            for e in self.out_e[v]:
                if dis[e] or (extra_disabled and e in extra_disabled):
                    continue
                w = g.e_dst[e]
                if not seen[w]:
                    seen[w] = 1
                    stack.append(w)
                    nodes.append(w)
        nodes.sort(key=self._pos.__getitem__)
        return nodes

    def _ref_eff(self, run: list, extra_dis: set) -> list:
        """Effective arc delays of the full run of `run` (cached): the delays a path has in the real
        design, with every tree balanced for all its active inputs."""
        cache = self.__dict__.setdefault("_ref_cache", {})
        key = (hash(tuple(id(sp) for sp in run)), len(extra_dis) if extra_dis else 0)
        eff = cache.get(key)
        if eff is None:
            eff = self.propagate(run, extra_dis)[2]
            if len(cache) >= 8:
                cache.pop(next(iter(cache)))
            cache[key] = eff
        return eff

    def propagate(self, starts: list[StartPoint], extra_disabled: set | None = None, only: list | None = None,
                  eff_ref: list | None = None):
        """Arrival times from `starts`.  `only` restricts the work to those nodes (topological order).
        With `eff_ref` (the effective arc delays of a full run) a tree node is not re-balanced for the
        inputs that are active here: a path keeps the delay it has in the full design, which is what a
        restricted run (a few startpoints) must report."""
        g = self.g
        n = g.n
        arr = [NEG] * n
        pe = [-1] * n
        eff = list(self.ed) if eff_ref is None else list(eff_ref)
        for sp in starts:
            a0 = sp.arrival + sp.wire * self.wire_scale + sp.load * self.load_scale
            if a0 > arr[sp.node]:
                arr[sp.node] = a0
        dis = self.disabled
        esrc = g.e_src
        ed = self.ed if eff_ref is None else eff_ref
        kind, tg = g.kind, self.tg
        for v in (self.order if only is None else only):
            ins = self.in_e[v]
            if not ins:
                continue
            if kind[v] == MAX or eff_ref is not None:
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
    def _capture(self, ep: EndPoint, sp: StartPoint | None) -> tuple[float, float, bool]:
        """(capture clock period, fraction of it between launch and capture edge, is-CDC)."""
        domains = self.domains
        cap_dom = ep.domain or (domains[0] if domains else None)
        Tc = self.tech.period_for(cap_dom)
        cdc = bool(sp is not None and sp.domain and cap_dom and sp.domain != cap_dom)
        lphase = sp.phase if (sp is not None and sp.domain) else 0.0
        frac = (ep.phase - lphase) % 1.0
        if frac <= 1e-9:
            frac = 1.0
        return Tc, frac, cdc

    def _split_runs(self, starts: list) -> list:
        """One propagation per launching clock (+ one for unclocked startpoints) when the design
        has several clocks, so that a clock-domain crossing never hides a same-domain path."""
        if len(self.domains) <= 1:
            return [starts]
        by = defaultdict(list)
        for sp in starts:
            by[sp.domain or ""].append(sp)
        return [by[k] for k in sorted(by)]

    def _scenarios(self, exc: Exceptions) -> list:
        """Partition the (startpoint, endpoint) pairs by the timing exceptions that apply to them.

        Returns [(startpoints, endpoint-index set or None, cycles, note)].  All rules act together:
        a false path removes its startpoints for the endpoints it names, whatever the other rules
        say; a multicycle rule relaxes the remaining pairs it covers, the most specific rule winning
        (-from and -to > -from > -to, the last one on a tie) as in SDC."""
        g = self.g
        rules = [("fp", r.get("from"), r.get("to"), 1) for r in exc.false_paths]
        rules += [("mc", r.get("from"), r.get("to"), max(1, int(r.get("cycles", 2)))) for r in exc.multicycle]
        if not rules:
            return [(list(g.starts), None, 1, "")]
        spec = [(0 if _wild(f) else 2) + (0 if _wild(t) else 1) for _, f, t, _ in rules]
        groups: dict = defaultdict(set)
        for i, ep in enumerate(g.ends):
            sig = tuple(k for k, r in enumerate(rules) if _match(r[2], ep.signal, ep.group))
            groups[sig].add(i)
        smatch = [[_match(r[1], sp.signal, sp.group) for r in rules] for sp in g.starts]
        out = []
        for sig, eps in groups.items():
            if not sig:
                out.append((list(g.starts), eps, 1, ""))
                continue
            by_cyc: dict = defaultdict(list)
            excluded = 0
            for si, sp in enumerate(g.starts):
                cyc, best, fp = 1, -1, False
                for k in sig:
                    if not smatch[si][k]:
                        continue
                    if rules[k][0] == "fp":
                        fp = True
                        break
                    if spec[k] >= best:
                        best, cyc = spec[k], rules[k][3]
                if fp:
                    excluded += 1
                else:
                    by_cyc[cyc].append(sp)
            for cyc, sts in sorted(by_cyc.items()):
                note = f"multicycle {cyc}" if cyc > 1 else ("false paths excluded" if excluded else "")
                out.append((sts, eps, cyc, note))
        return out

    def analyze(self, exc: Exceptions | None = None, annotate: bool = True, start_filter=None,
                end_filter=None) -> dict:
        """Full analysis, or - with `start_filter` / `end_filter` (collections of indices into
        g.starts / g.ends) - only the paths from those startpoints to those endpoints, with the same
        exception, multicycle and clock-domain semantics (used by interactive viewers)."""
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

        sf = {id(g.starts[i]) for i in start_filter} if start_filter is not None else None
        ef = set(end_filter) if end_filter is not None else None
        results: dict[int, EndpointResult] = {}
        cdc: dict = {}
        e_slack = [POS] * g.m if annotate else None
        e_arr = [NEG] * g.m if annotate else None
        e_eff = [0.0] * g.m if annotate else None
        # every scenario (exception class x launching clock) is one forward propagation; its
        # backward pass only sees the endpoints of that scenario, so the line annotation never
        # mixes a false / multicycle / cross-domain path with the required time of another one
        for starts, filt, cyc, note in self._scenarios(exc):
            if ef is not None:
                filt = ef if filt is None else (filt & ef)
                if not filt:
                    continue
            for run in self._split_runs(starts):
                if not run:
                    continue
                if sf is not None:
                    sub = [sp for sp in run if id(sp) in sf]
                    if not sub:
                        continue
                    arr, pe, eff = self.propagate(sub, extra_dis, self.forward_order(sub, extra_dis),
                                                  self._ref_eff(run, extra_dis))
                else:
                    arr, pe, eff = self.propagate(run, extra_dis)
                tmp: dict = {}
                self._collect(arr, pe, eff, tmp, cdc, filt, cyc, note)
                for i, r in tmp.items():
                    cur = results.get(i)
                    if cur is None or r.slack < cur.slack:
                        results[i] = r
                if annotate and tmp:
                    req = self._required(tmp, eff, extra_dis)
                    self._annotate(arr, req, eff, e_slack, e_arr, extra_dis, e_eff)
        cdc_only = sorted({i for (i, _) in cdc if i not in results})
        return {
            "endpoints": sorted(results.values(), key=lambda r: r.slack),
            "cdc": sorted(cdc.values(), key=lambda r: r.slack),
            "cdc_only_endpoints": cdc_only,
            "edge_slack": e_slack, "edge_arrival": e_arr, "edge_delay": e_eff,
            "loops": self.loops, "domains": self.domains,
        }

    def _collect(self, arr, pe, eff, results: dict, cdc: dict, filt=None, cycles: int = 1, note: str = ""):
        unc = self.tech.uncertainty
        for i, ep in enumerate(self.g.ends):
            if filt is not None and i not in filt:
                continue
            a = arr[ep.node]
            if a == NEG:
                continue
            edges, s = self.trace(ep.node, pe)
            sp = self.start_of.get(s)
            Tc, frac, is_cdc = self._capture(ep, sp)
            reqd = Tc * (frac + cycles - 1) - ep.setup - unc
            r = EndpointResult(ep, a, reqd, reqd - a, sp, edges, is_cdc, note, cycles,
                               [eff[e] for e in edges], frac)
            if is_cdc:
                key = (i, sp.domain if sp else None)
                cur = cdc.get(key)
                if cur is None or r.slack < cur.slack:
                    cdc[key] = r
                continue
            cur = results.get(i)
            if cur is None or r.slack < cur.slack:
                results[i] = r

    def _annotate(self, arr, req, eff, e_slack, e_arr, extra_dis, e_eff=None) -> None:
        g = self.g
        src, dst, dis = g.e_src, g.e_dst, self.disabled
        for e in range(g.m):
            if dis[e] or (extra_dis and e in extra_dis):
                continue
            a = arr[src[e]]
            if a == NEG:
                continue
            rq = req[dst[e]]
            if rq == POS:
                continue
            t = a + eff[e]
            if rq - t < e_slack[e]:
                e_slack[e] = rq - t
            if t > e_arr[e]:
                e_arr[e] = t
                if e_eff is not None:
                    e_eff[e] = eff[e]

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
