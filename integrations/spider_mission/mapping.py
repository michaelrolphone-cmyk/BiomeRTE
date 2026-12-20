"""Build bounded planner candidates from the mapper's certified two-dimensional projection."""
from collections import deque

from .policy import DIRECTIONS

NEIGHBOURS = ((1, 0), (0, 1), (-1, 0), (0, -1))


def routes(origin, safe, observed, first_steps, uncertain, loop_candidates, places):
    """first_steps maps safe adjacent cells to directions certified in the current body frame.

    The provider's swept-body projection owns clearance. Observed space can include occupied
    columns. Only safe columns enter the search. Candidate IDs stay stable across observations.
    """
    if origin not in safe:
        return []
    queue, visited = deque(), {origin}
    for cell, direction in sorted(first_steps.items()):
        if (direction in DIRECTIONS and cell in safe and
                (cell[0] - origin[0], cell[1] - origin[1]) in NEIGHBOURS):
            queue.append((cell, direction, 1))
            visited.add(cell)
    found = []
    while queue:
        cell, direction, distance = queue.popleft()
        neighbours = [(cell[0] + dx, cell[1] + dy) for dx, dy in NEIGHBOURS]
        unknown = sum(n not in observed for n in neighbours)
        labels = places.get(cell, ())
        if unknown or cell in uncertain or cell in loop_candidates or labels:
            found.append({"id": f"{direction}/{cell[0]}/{cell[1]}", "direction": direction,
                          "target": list(cell), "clear": True, "new_cells": unknown,
                          "uncertain_cells": int(cell in uncertain), "loop_closure": cell in loop_candidates,
                          "places": list(labels), "path_length_cells": distance})
        for n in neighbours:
            if n in safe and n not in visited:
                visited.add(n)
                queue.append((n, direction, distance + 1))
    return found


class ObservationCache:
    """Read one atomic projection of a persistent spider stream and its revision-pinned local grid."""
    def __init__(self, read_projection, resolve_original_effect, resolve_criteria):
        self.read_projection = read_projection
        self.original_effect = resolve_original_effect
        self.criterion_receipts = resolve_criteria

    def snapshot(self, world, bounds, objective):
        frame, grid = self.read_projection(world, bounds)
        frame = dict(frame, routes=[])
        if (grid is not None and grid["robot_id"] == frame.get("robot_id") == "spider"
                and grid["world_id"] == frame.get("world_id") == world
                and grid["local_map_id"] == frame.get("local_map_id")
                and grid["revision"] == frame.get("range_revision")
                and grid["frame_id"] == frame.get("frame_id") and grid["bounds"] == bounds):
            frame["routes"] = routes(grid["origin"], grid["safe"], grid["observed"], grid["first_steps"],
                                     grid["uncertain"], grid["loop_candidates"], grid["places"])
        return frame
