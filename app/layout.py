"""Deterministic layered tree layout.

UniFi topologies are almost always trees (with a few redundant links), so a
tidy-tree pass gives excellent results without a Node/Java dependency. The
interface is intentionally small; swapping in ELK later only means replacing
``layout_graph``.
"""

from __future__ import annotations

from collections import defaultdict, deque

from app import catalog
from app.models import Graph, Node


def layout_graph(graph: Graph, h_gap: float = 56, v_gap: float = 96, margin: float = 48) -> Graph:
    nodes: dict[str, Node] = {n.id: n for n in graph.nodes}
    if not nodes:
        graph.width = graph.height = 0
        return graph

    adj: dict[str, list[str]] = defaultdict(list)
    pair_edge = {}
    for edge in graph.edges:
        if edge.source not in nodes or edge.target not in nodes or edge.source == edge.target:
            continue
        adj[edge.source].append(edge.target)
        adj[edge.target].append(edge.source)
        pair_edge.setdefault((edge.source, edge.target), edge)
        pair_edge.setdefault((edge.target, edge.source), edge)

    def child_key(parent_id: str, child_id: str) -> tuple:
        edge = pair_edge.get((parent_id, child_id))
        port = None
        if edge:
            port = edge.source_port if edge.source == parent_id else edge.target_port
        node = nodes[child_id]
        return (
            port if port is not None else 999,
            catalog.family_rank(node.kind),
            (node.label or "").lower(),
        )

    roots = [n.id for n in graph.nodes if n.kind == "internet"]
    if not roots:
        roots = [n.id for n in graph.nodes if n.kind == "gateway"]
    if not roots:
        roots = [graph.nodes[0].id]

    depth: dict[str, int] = {}
    children: dict[str, list[str]] = defaultdict(list)
    component_roots: list[str] = []

    def bfs(root: str) -> None:
        if root in depth:
            return
        component_roots.append(root)
        depth[root] = 0
        queue = deque([root])
        while queue:
            current = queue.popleft()
            seen = set()
            neighbours = []
            for candidate in adj.get(current, ()):
                if candidate not in seen:
                    seen.add(candidate)
                    neighbours.append(candidate)
            neighbours.sort(key=lambda child: child_key(current, child))
            for neighbour in neighbours:
                if neighbour not in depth:
                    depth[neighbour] = depth[current] + 1
                    children[current].append(neighbour)
                    queue.append(neighbour)

    for root in roots:
        bfs(root)
    for node in graph.nodes:
        if node.id not in depth:
            bfs(node.id)

    # Vertical band per layer, sized by the tallest node in it.
    layer_height: dict[int, float] = defaultdict(float)
    for node in graph.nodes:
        d = depth[node.id]
        layer_height[d] = max(layer_height[d], node.height)
    layer_y: dict[int, float] = {}
    cursor_y = margin
    for d in sorted(layer_height):
        layer_y[d] = cursor_y
        cursor_y += layer_height[d] + v_gap

    subtree: dict[str, float] = {}

    def measure(node_id: str) -> float:
        kids = children.get(node_id, [])
        own = nodes[node_id].width
        if not kids:
            width = own
        else:
            width = sum(measure(k) for k in kids) + h_gap * (len(kids) - 1)
            width = max(width, own)
        subtree[node_id] = width
        return width

    def place(node_id: str, left: float) -> None:
        width = subtree[node_id]
        node = nodes[node_id]
        node.x = left + width / 2 - node.width / 2
        node.y = layer_y[depth[node_id]]
        cursor = left
        for kid in children.get(node_id, []):
            place(kid, cursor)
            cursor += subtree[kid] + h_gap

    cursor_x = margin
    for root in component_roots:
        measure(root)
        place(root, cursor_x)
        cursor_x += subtree[root] + h_gap * 2

    max_x = max(n.right for n in graph.nodes)
    max_y = max(n.bottom for n in graph.nodes)
    graph.width = max_x + margin
    graph.height = max_y + margin
    return graph
