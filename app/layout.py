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

    # Bottom-up block layout. A node's children are packed into rows no wider
    # than max_width, so a switch with 40 clients becomes a compact grid rather
    # than an 8,000 px strip. Rows are centred under the parent.
    block_w: dict[str, float] = {}
    block_h: dict[str, float] = {}
    rows: dict[str, list[list[str]]] = {}

    def pack(kids: list[str]) -> list[list[str]]:
        packed: list[list[str]] = []
        row: list[str] = []
        row_width = 0.0
        for kid in kids:
            width = block_w[kid]
            extra = width if not row else width + h_gap
            if row and row_width + extra > max_width:
                packed.append(row)
                row = [kid]
                row_width = width
            else:
                row.append(kid)
                row_width += extra
        if row:
            packed.append(row)
        return packed

    def measure(node_id: str) -> tuple[float, float]:
        node = nodes[node_id]
        kids = children.get(node_id, [])
        if not kids:
            block_w[node_id] = node.width
            block_h[node_id] = node.height
            return block_w[node_id], block_h[node_id]

        for kid in kids:
            measure(kid)
        packed = pack(kids)
        rows[node_id] = packed
        row_widths = [
            sum(block_w[k] for k in row) + h_gap * (len(row) - 1)
            for row in packed
        ]
        row_heights = [max(block_h[k] for k in row) for row in packed]
        width = max([node.width, *row_widths])
        height = node.height + v_gap + sum(row_heights) + v_gap * (len(packed) - 1)
        block_w[node_id] = width
        block_h[node_id] = height
        return width, height

    def place(node_id: str, left: float, top: float) -> None:
        node = nodes[node_id]
        width = block_w[node_id]
        node.x = left + width / 2 - node.width / 2
        node.y = top
        packed = rows.get(node_id)
        if not packed:
            return
        child_top = top + node.height + v_gap
        for row in packed:
            row_width = sum(block_w[k] for k in row) + h_gap * (len(row) - 1)
            cursor = left + (width - row_width) / 2
            for kid in row:
                place(kid, cursor, child_top)
                cursor += block_w[kid] + h_gap
            child_top += max(block_h[k] for k in row) + v_gap

    cursor_x = margin
    for root in component_roots:
        measure(root)
        place(root, cursor_x, margin)
        cursor_x += block_w[root] + h_gap * 2

    max_x = max(n.right for n in graph.nodes)
    max_y = max(n.bottom for n in graph.nodes)
    graph.width = max_x + margin
    graph.height = max_y + margin
    return graph
