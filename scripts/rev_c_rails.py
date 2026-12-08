"""Route front power trunks inside the clearance geometry computed by Rev C."""

from collections import defaultdict
from heapq import heappop, heappush
from math import dist, hypot

import numpy as np
from shapely import contains_xy, prepare
from shapely.geometry import LineString


GRID = 0.30
STEPS = [(dx, dy, hypot(dx, dy)) for dx in (-1, 0, 1) for dy in (-1, 0, 1) if dx or dy]


def point(node):
    return tuple(i*GRID for i in node)


def rail_paths(allowed, taps, board_size):
    prepare(allowed)
    x, y = np.meshgrid(*(np.arange(0, length, GRID) for length in board_size))
    usable = contains_xy(allowed, x, y)
    height, width = usable.shape

    def visible(a, b):
        return a == b or allowed.covers(LineString([a, b]))

    def anchor(tap):
        px, py = (round(float(t)/GRID) for t in tap)
        nodes = [(px+dx, py+dy) for dx in range(-3, 4) for dy in range(-3, 4)
                 if 0 <= px+dx < width and 0 <= py+dy < height and usable[py+dy, px+dx]]
        for node in sorted(nodes, key=lambda q: dist(point(q), tap)):
            if visible(tap, point(node)):
                return node
        raise RuntimeError(f"Power tap is outside its route domain: {tap}")

    connections = [(tap, anchor(tap)) for tap in taps]
    junctions = {node for tap, node in connections}
    network = {connections[0][1]}
    graph = defaultdict(set)
    for tap, node in connections:
        if tap != point(node):
            yield [tap, point(node)]

    remaining = junctions - network
    while remaining:
        start = min(remaining, key=lambda q: (min(dist(q, n) for n in network), q))
        queue = [(0.0, start)]
        cost = {start: 0}
        previous = {}
        while queue:
            length, node = heappop(queue)
            if length != cost[node]:
                continue
            if node in network:
                break
            nx, ny = node
            for dx, dy, step in STEPS:
                vx, vy = nx+dx, ny+dy
                if not (0 <= vx < width and 0 <= vy < height and usable[vy, vx]):
                    continue
                # Do not cut across the corner of a blocked grid cell.
                if dx and dy and not (usable[ny, vx] and usable[vy, nx]):
                    continue
                neighbor = (vx, vy)
                new_cost = length+step
                if new_cost < cost.get(neighbor, float("inf")):
                    cost[neighbor] = new_cost
                    previous[neighbor] = node
                    heappush(queue, (new_cost, neighbor))
        else:
            raise RuntimeError(f"No power route from {point(start)}")
        while node != start:
            neighbor = previous[node]
            graph[node].add(neighbor)
            graph[neighbor].add(node)
            network.add(neighbor)
            node = neighbor
        remaining.difference_update(network)

    junctions.update(node for node, adjacent in graph.items() if len(adjacent) != 2)
    for junction in sorted(junctions):
        while graph[junction]:
            node = junction
            path = [point(node)]
            while graph[node]:
                neighbor = min(graph[node])
                graph[node].remove(neighbor)
                graph[neighbor].remove(node)
                path.append(point(neighbor))
                node = neighbor
                if node in junctions:
                    break
            simplified = [path[0]]
            start = 0
            while start < len(path)-1:
                end = next((j for j in range(len(path)-1, start, -1)
                            if visible(path[start], path[j])), None)
                if end is None:
                    raise RuntimeError(f"Power grid segment violates clearance near {path[start]}")
                simplified.append(path[end])
                start = end
            yield simplified
