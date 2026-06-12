"""Route graph (VOID LEDGER).

Stations are nodes; routes are undirected weighted edges carrying a fuel cost,
a travel time in ticks, an optional (paid) express lane, and a hazard level
that scales interdiction risk. The graph supports neighbour lookup and
shortest-path planning by either fuel or ticks — the data behind the NAVCOMP
app. Pure data + algorithms; no `ui/` import, no `Market` dependency.
"""
from __future__ import annotations
import heapq
from dataclasses import dataclass


@dataclass(frozen=True)
class Route:
    a: int
    b: int
    fuel_cost: float
    distance_ticks: int
    hazard_level: float            # 0-1
    has_express_lane: bool = False
    express_fee: float = 0.0       # credits, only if express used

    def other(self, sid: int) -> int:
        return self.b if sid == self.a else self.a


class RouteGraph:
    """Undirected multigraph keyed by station id."""

    def __init__(self) -> None:
        self._adj: dict[int, list[Route]] = {}
        self.routes: list[Route] = []

    # ----------------------------------------------------- construction
    def add_station(self, sid: int) -> None:
        self._adj.setdefault(sid, [])

    def add_route(self, r: Route) -> None:
        self.add_station(r.a)
        self.add_station(r.b)
        self._adj[r.a].append(r)
        self._adj[r.b].append(r)
        self.routes.append(r)

    def has_edge(self, a: int, b: int) -> bool:
        return any(r.other(a) == b for r in self._adj.get(a, ()))

    # ----------------------------------------------------- queries
    @property
    def n_stations(self) -> int:
        return len(self._adj)

    @property
    def n_routes(self) -> int:
        return len(self.routes)

    def neighbors(self, sid: int) -> list[Route]:
        return list(self._adj.get(sid, ()))

    def degree(self, sid: int) -> int:
        return len(self._adj.get(sid, ()))

    def is_connected(self) -> bool:
        if not self._adj:
            return True
        start = next(iter(self._adj))
        seen = {start}
        stack = [start]
        while stack:
            cur = stack.pop()
            for r in self._adj[cur]:
                nb = r.other(cur)
                if nb not in seen:
                    seen.add(nb)
                    stack.append(nb)
        return len(seen) == len(self._adj)

    def _weight(self, r: Route, by: str, use_express: bool) -> float:
        if by == "fuel":
            return r.fuel_cost + (r.express_fee if (use_express and r.has_express_lane) else 0.0)
        if by == "ticks":
            # an express lane roughly halves travel time when taken
            t = r.distance_ticks
            if use_express and r.has_express_lane:
                t = max(1, int(round(t * 0.5)))
            return float(t)
        raise ValueError(f"unknown weight {by!r}")

    def shortest_path(self, src: int, dst: int, by: str = "ticks",
                      use_express: bool = False) -> tuple[list[int], float]:
        """Dijkstra. Returns (path of station ids incl. endpoints, total cost).
        Empty path with inf cost if unreachable."""
        if src == dst:
            return [src], 0.0
        dist: dict[int, float] = {src: 0.0}
        prev: dict[int, int] = {}
        pq: list[tuple[float, int]] = [(0.0, src)]
        while pq:
            d, cur = heapq.heappop(pq)
            if cur == dst:
                break
            if d > dist.get(cur, float("inf")):
                continue
            for r in self._adj.get(cur, ()):
                nb = r.other(cur)
                nd = d + self._weight(r, by, use_express)
                if nd < dist.get(nb, float("inf")):
                    dist[nb] = nd
                    prev[nb] = cur
                    heapq.heappush(pq, (nd, nb))
        if dst not in dist:
            return [], float("inf")
        path = [dst]
        while path[-1] != src:
            path.append(prev[path[-1]])
        path.reverse()
        return path, dist[dst]
