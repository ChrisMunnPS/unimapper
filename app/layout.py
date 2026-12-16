"""Deterministic layered layout with crossing minimisation.

UniFi topologies are mostly trees with a few redundant or wireless links. This
module assigns nodes to BFS layers, orders each layer with barycenter sweeps to
keep related branches together, and then compacts the rows while centring
parents over their children. It is deliberately dependency-free: the result is
not a full ELK port, but it preserves ELK's useful properties for the shape of
network diagrams - a clear top-down rank, a low crossing count and a bounded
width for very wide client fan-outs.
"""

from __future__ import annotations

from collections import defaultdict, deque

from app import catalog
from app.models import Graph, Node


def _count_inversions(values: list[int]) -> int:
    """Count crossing pairs in a sequence in O(n log n)."""
    if len(values) < 2:
        return 0

    def sort_count(items: list[int]) -> tuple[list[int], int]:
        if len(items) < 2:
            return items, 0
        middle = len(items) // 2
        left, left_count = sort_count(items[:middle])
        right, right_count = sort_count(items[middle:])
        merged: list[int] = []
        count = left_count + right_count
        left_index = right_index = 0
        while left_index < len(left) and right_index < len(right):
            if left[left_index] <= right[right_index]:
                merged.append(left[left_index])
                left_index += 1
            else:
                merged.append(right[right_index])
                right_index += 1
                count += len(left) - left_index
        merged.extend(left[left_index:])
        merged.extend(right[right_index:])
        return merged, count

    return sort_count(values)[1]


def layout_graph(
    graph: Graph,
    h_gap: float = 56,
    v_gap: float = 96,
    margin: float = 48,
    max_width: float = 1800,
) -> Graph:
    nodes: dict[str, Node] = {n.id: n for n in graph.nodes}
    if not nodes:
        graph.width = graph.height = 0
        return graph

    edges = [
        edge
        for edge in graph.edges
        if edge.source in nodes and edge.target in nodes and edge.source != edge.target
    ]
    adj: dict[str, list[str]] = defaultdict(list)
    pair_edge = {}
    for edge in edges:
        adj[edge.source].append(edge.target)
        adj[edge.target].append(edge.source)
        pair_edge.setdefault((edge.source, edge.target), edge)
        pair_edge.setdefault((edge.target, edge.source), edge)

    def port_key(parent_id: str, child_id: str) -> int:
        edge = pair_edge.get((parent_id, child_id))
        if not edge:
            return 999
        return (
            edge.source_port
            if edge.source == parent_id
            else edge.target_port
        ) or 999

    def child_key(parent_id: str, child_id: str) -> tuple:
        node = nodes[child_id]
        return (
            port_key(parent_id, child_id),
            catalog.family_rank(node.kind),
            (node.label or "").lower(),
        )

    roots = [n.id for n in graph.nodes if n.kind == "internet"]
    if not roots:
        roots = [n.id for n in graph.nodes if n.kind == "gateway"]
    if not roots:
        roots = [graph.nodes[0].id]

    depth: dict[str, int] = {}
    parent: dict[str, str | None] = {}
    discovery: list[str] = []

    def bfs(root: str) -> None:
        if root in depth:
            return
        depth[root] = 0
        parent[root] = None
        discovery.append(root)
        queue = deque([root])
        while queue:
            current = queue.popleft()
            neighbours = sorted(
                {candidate for candidate in adj.get(current, ())},
                key=lambda child: child_key(current, child),
            )
            for neighbour in neighbours:
                if neighbour not in depth:
                    depth[neighbour] = depth[current] + 1
                    parent[neighbour] = current
                    discovery.append(neighbour)
                    queue.append(neighbour)

    for root in roots:
        bfs(root)
    for node in graph.nodes:
        if node.id not in depth:
            bfs(node.id)

    max_depth = max(depth.values())
    layers: list[list[str]] = [[] for _ in range(max_depth + 1)]
    for node_id in discovery:
        layers[depth[node_id]].append(node_id)

    # Best ordering found while sweeping. A plain tree keeps its port order;
    # redundant links can pull a branch towards its other parent.
    position: dict[str, int] = {}
    for layer in layers:
        for index, node_id in enumerate(layer):
            position[node_id] = index

    def crossing_count(ordering: list[list[str]]) -> int:
        pos = {
            node_id: index
            for layer in ordering
            for index, node_id in enumerate(layer)
        }
        total = 0
        for boundary in range(len(ordering) - 1):
            segments = []
            for edge in edges:
                source_depth = depth[edge.source]
                target_depth = depth[edge.target]
                if source_depth == target_depth:
                    continue
                if source_depth > target_depth:
                    source_depth, target_depth = target_depth, source_depth
                if source_depth <= boundary < target_depth:
                    segments.append((pos[edge.source], pos[edge.target]))
            if len(segments) < 2:
                continue
            segments.sort()
            targets = [target for _source, target in segments]
            total += _count_inversions(targets)
        return total

    def sort_layer(layer_index: int, direction: int) -> None:
        layer = layers[layer_index]
        current = {node_id: index for index, node_id in enumerate(layer)}
        keyed = []
        for node_id in layer:
            neighbours = [
                neighbour
                for neighbour in adj.get(node_id, ())
                if depth.get(neighbour) == layer_index + direction
            ]
            if neighbours:
                barycenter = sum(position[n] for n in neighbours) / len(neighbours)
            else:
                barycenter = float(current[node_id])
            primary = parent.get(node_id)
            if direction < 0 and primary is not None:
                tie = (position[primary], port_key(primary, node_id))
            else:
                children = [
                    child
                    for child in adj.get(node_id, ())
                    if depth.get(child) == layer_index + 1
                ]
                tie = (
                    min((position[child] for child in children), default=position[node_id]),
                    min((port_key(node_id, child) for child in children), default=999),
                )
            keyed.append((barycenter, tie, current[node_id], node_id))
        keyed.sort(key=lambda item: (item[0], item[1], item[2]))
        layers[layer_index] = [item[3] for item in keyed]
        for index, node_id in enumerate(layers[layer_index]):
            position[node_id] = index

    best = [list(layer) for layer in layers]
    best_crossings = crossing_count(best)
    for iteration in range(8):
        if iteration % 2 == 0:
            for layer_index in range(1, len(layers)):
                sort_layer(layer_index, -1)
        else:
            for layer_index in range(len(layers) - 2, -1, -1):
                sort_layer(layer_index, 1)
        score = crossing_count(layers)
        if score < best_crossings:
            best = [list(layer) for layer in layers]
            best_crossings = score
    layers = best
    for layer in layers:
        for index, node_id in enumerate(layer):
            position[node_id] = index

    # Barycenters are a good first guess but can still leave avoidable
    # crossings, especially around a node with links to both ends of a layer.
    # Adjacent transpositions polish the order and only keep strict
    # improvements, so the result is never worse than the swept ordering.
    def neighbour_positions(node_id: str, layer_index: int) -> list[int]:
        return [
            position[neighbour]
            for neighbour in adj.get(node_id, ())
            if depth.get(neighbour) == layer_index
        ]

    for _ in range(4):
        improved = False
        for layer_index, layer in enumerate(layers):
            for index in range(len(layer) - 1):
                first, second = layer[index], layer[index + 1]
                delta = 0
                above = layer_index - 1
                below = layer_index + 1
                if above >= 0:
                    first_positions = neighbour_positions(first, above)
                    second_positions = neighbour_positions(second, above)
                    delta += sum(
                        1
                        for a in first_positions
                        for b in second_positions
                        if a < b
                    ) - sum(
                        1
                        for a in first_positions
                        for b in second_positions
                        if a > b
                    )
                if below < len(layers):
                    first_positions = neighbour_positions(first, below)
                    second_positions = neighbour_positions(second, below)
                    delta += sum(
                        1
                        for a in first_positions
                        for b in second_positions
                        if a < b
                    ) - sum(
                        1
                        for a in first_positions
                        for b in second_positions
                        if a > b
                    )
                if delta < 0:
                    layer[index], layer[index + 1] = second, first
                    position[first], position[second] = index + 1, index
                    improved = True
        if not improved:
            break

    # Wrap each layer into rows no wider than ``max_width``. All rows of a
    # layer sit above the next layer, so every ordinary tree link stays
    # top-down even when a fan-out needs several rows.
    layer_rows: list[list[list[str]]] = []
    layer_widths: list[float] = []
    for layer in layers:
        rows: list[list[str]] = []
        row: list[str] = []
        row_width = 0.0
        for node_id in layer:
            width = nodes[node_id].width
            extra = width if not row else width + h_gap
            if row and row_width + extra > max_width:
                rows.append(row)
                row = [node_id]
                row_width = width
            else:
                row.append(node_id)
                row_width += extra
        if row:
            rows.append(row)
        layer_rows.append(rows)
        layer_widths.append(
            max(
                sum(nodes[n].width for n in candidate) + h_gap * (len(candidate) - 1)
                for candidate in rows
            )
        )

    canvas_width = max(layer_widths, default=0.0)
    cursor_y = margin
    for row_list in layer_rows:
        for row in row_list:
            row_width = sum(nodes[n].width for n in row) + h_gap * (len(row) - 1)
            cursor_x = margin + (canvas_width - row_width) / 2
            row_height = max(nodes[n].height for n in row)
            for node_id in row:
                node = nodes[node_id]
                node.x = cursor_x
                node.y = cursor_y
                cursor_x += node.width + h_gap
            cursor_y += row_height + v_gap

    def pack_rows() -> None:
        for row_list in layer_rows:
            for row in row_list:
                if not row:
                    continue
                row_width = sum(nodes[n].width for n in row) + h_gap * (len(row) - 1)
                centre = sum(nodes[n].x + nodes[n].width / 2 for n in row) / len(row)
                left = max(margin, centre - row_width / 2)
                for node_id in row:
                    node = nodes[node_id]
                    node.x = left
                    left += node.width + h_gap

    def centre_of(node_id: str) -> float:
        return nodes[node_id].x + nodes[node_id].width / 2

    def align_to(layer_index: int, direction: int) -> None:
        for row in layer_rows[layer_index]:
            for node_id in row:
                neighbours = [
                    neighbour
                    for neighbour in adj.get(node_id, ())
                    if depth.get(neighbour) == layer_index + direction
                ]
                if not neighbours:
                    continue
                target = sum(centre_of(n) for n in neighbours) / len(neighbours)
                nodes[node_id].x = target - nodes[node_id].width / 2

    # Alternate parent-alignment and child-alignment, compacting after each
    # pass so the result stays overlap-free.
    for _ in range(3):
        for layer_index in range(1, len(layers)):
            align_to(layer_index, -1)
        pack_rows()
        for layer_index in range(len(layers) - 2, -1, -1):
            align_to(layer_index, 1)
        pack_rows()

    # Alignment can move a branch right of the initial canvas. Normalise the
    # origin so the sheet keeps a predictable margin and width.
    min_x = min(n.x for n in graph.nodes)
    if min_x != margin:
        for node in graph.nodes:
            node.x += margin - min_x

    max_x = max(n.right for n in graph.nodes)
    max_y = max(n.bottom for n in graph.nodes)
    graph.width = max_x + margin
    graph.height = max_y + margin
    return graph
