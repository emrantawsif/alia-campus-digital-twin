"""Navigation graph and multi-floor A* for the campus robots.

Nodes carry ``x, y, z, floor, kind, heading, lane``; edges carry ``kind, lane, width, cost`` and,
for elevator edges, the elevator id. The planner returns a node path which ``legs()`` cuts into
drive legs (one floor each) and elevator rides.
"""

import heapq
import math

ELEVATOR_SPEED = 1.0       # m/s cabin speed used for cost estimates
ROBOT_SPEED = 0.8          # m/s used to turn times into metres


class NavGraph:
    def __init__(self, nodes, edges):
        self.nodes = {n['id']: n for n in nodes}
        self.edges = edges
        self.adj = {nid: [] for nid in self.nodes}
        for e in edges:
            self.adj[e['a']].append((e['b'], e))
            self.adj[e['b']].append((e['a'], e))

    def neighbours(self, nid):
        return self.adj.get(nid, [])

    def edge_between(self, a, b):
        for n, e in self.adj.get(a, []):
            if n == b:
                return e
        return None

    def nearest(self, x, y, floor, kinds=None, max_dist=None):
        best, bd = None, None
        for n in self.nodes.values():
            if n['floor'] != floor or (kinds and n['kind'] not in kinds):
                continue
            d = math.hypot(n['x'] - x, n['y'] - y)
            if bd is None or d < bd:
                best, bd = n['id'], d
        if max_dist is not None and bd is not None and bd > max_dist:
            return None
        return best

    # ------------------------------------------------------------------ planning
    def edge_cost(self, e, elevator_wait=None, penalties=None):
        c = e['cost']
        k = e['kind']
        if k == 'elevator':
            wait = (elevator_wait or {}).get(e.get('elevator'), 20.0)
            c = wait * ROBOT_SPEED + c / ELEVATOR_SPEED * ROBOT_SPEED + 6.0
        elif k == 'elevator_door':
            c += 2.0
        elif k in ('door', 'spur'):
            c += 0.5
        if penalties:
            c += penalties.get((e['a'], e['b']), 0.0) + penalties.get((e['b'], e['a']), 0.0)
        return c

    def plan(self, start, goal, blocked_nodes=(), blocked_edges=(), elevator_wait=None, penalties=None,
             allow_outdoor=False, allowed_elevators=None):
        """A* from node ``start`` to node ``goal``. Returns (path, cost) or (None, inf)."""
        if start == goal:
            return [start], 0.0
        blocked_nodes = set(blocked_nodes)
        blocked_edges = set(blocked_edges)
        g = self.nodes[goal]

        def h(nid):
            n = self.nodes[nid]
            return math.hypot(n['x'] - g['x'], n['y'] - g['y']) + abs(n['z'] - g['z']) * 2.0

        open_heap = [(h(start), 0.0, start)]
        came = {}
        best = {start: 0.0}
        closed = set()
        while open_heap:
            f, gc, cur = heapq.heappop(open_heap)
            if cur in closed:
                continue
            if cur == goal:
                path = [cur]
                while cur in came:
                    cur = came[cur]
                    path.append(cur)
                return path[::-1], gc
            closed.add(cur)
            for nb, e in self.adj.get(cur, []):
                if nb in closed or nb in blocked_nodes:
                    continue
                if (cur, nb) in blocked_edges or (nb, cur) in blocked_edges:
                    continue
                n = self.nodes[nb]
                if not allow_outdoor and n['kind'] == 'outdoor':
                    continue
                if e['kind'] == 'elevator' and allowed_elevators is not None and e.get('elevator') not in allowed_elevators:
                    continue
                ng = gc + self.edge_cost(e, elevator_wait, penalties)
                if ng < best.get(nb, float('inf')):
                    best[nb] = ng
                    came[nb] = cur
                    heapq.heappush(open_heap, (ng + h(nb), ng, nb))
        return None, float('inf')

    def costs_from(self, start, blocked_nodes=(), blocked_edges=(), allow_outdoor=False, allowed_elevators=None,
                   came=None):
        """Dijkstra from node ``start`` (or from several: {node: initial cost}) with the rules of ``plan``:
        {node: path cost} of every node it reaches. ``came`` (a dict) receives each node's predecessor."""
        blocked_nodes, blocked_edges = set(blocked_nodes), set(blocked_edges)
        best = dict(start) if isinstance(start, dict) else {start: 0.0}
        heap = [(c, n) for n, c in best.items()]
        heapq.heapify(heap)
        done = {}
        while heap:
            c, cur = heapq.heappop(heap)
            if cur in done:
                continue
            done[cur] = c
            for nb, e in self.adj.get(cur, []):
                if nb in done or nb in blocked_nodes or (cur, nb) in blocked_edges or (nb, cur) in blocked_edges:
                    continue
                if not allow_outdoor and self.nodes[nb]['kind'] == 'outdoor':
                    continue
                if e['kind'] == 'elevator' and allowed_elevators is not None and e.get('elevator') not in allowed_elevators:
                    continue
                nc = c + self.edge_cost(e)
                if nc < best.get(nb, float('inf')):
                    best[nb] = nc
                    if came is not None:
                        came[nb] = cur
                    heapq.heappush(heap, (nc, nb))
        return done

    def legs(self, path):
        """Cut a node path into [('drive', [nodes...]) | ('ride', elevator, from_floor, to_floor, cabin_from, cabin_to)]."""
        out = []
        cur = [path[0]]
        i = 0
        while i < len(path) - 1:
            a, b = path[i], path[i + 1]
            e = self.edge_between(a, b)
            if e and e['kind'] == 'elevator':
                # collapse consecutive elevator edges into one ride
                j = i + 1
                while j < len(path) - 1:
                    e2 = self.edge_between(path[j], path[j + 1])
                    if not (e2 and e2['kind'] == 'elevator'):
                        break
                    j += 1
                out.append(('drive', cur))
                out.append(('ride', e['elevator'], self.nodes[a]['floor'], self.nodes[path[j]]['floor'], a, path[j]))
                cur = [path[j]]
                i = j
            else:
                cur.append(b)
                i += 1
        out.append(('drive', cur))
        # a drive with a single node does not move the robot: drop it
        return [leg for leg in out if not (leg[0] == 'drive' and len(leg[1]) < 2)]

    def polyline(self, nodes):
        return [(self.nodes[n]['x'], self.nodes[n]['y']) for n in nodes]

    def lanes(self, nodes):
        """Per-vertex lane offset (keep right): the minimum lane of the two adjacent edges; 0 at the ends."""
        out = []
        for i, n in enumerate(nodes):
            if i == 0 or i == len(nodes) - 1:
                out.append(0.0)
                continue
            e0 = self.edge_between(nodes[i - 1], n)
            e1 = self.edge_between(n, nodes[i + 1])
            out.append(min(e0['lane'] if e0 else 0.0, e1['lane'] if e1 else 0.0))
        return out

    def path_length(self, nodes):
        return sum(math.hypot(self.nodes[a]['x'] - self.nodes[b]['x'], self.nodes[a]['y'] - self.nodes[b]['y'])
                   for a, b in zip(nodes, nodes[1:]))

    def components(self):
        seen, comps = set(), []
        for nid in self.nodes:
            if nid in seen:
                continue
            stack, comp = [nid], []
            seen.add(nid)
            while stack:
                c = stack.pop()
                comp.append(c)
                for nb, _ in self.adj[c]:
                    if nb not in seen:
                        seen.add(nb)
                        stack.append(nb)
            comps.append(comp)
        return comps
