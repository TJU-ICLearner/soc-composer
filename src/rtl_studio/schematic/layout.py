"""Deterministic layered placement for schematic blocks and pins."""

from collections import defaultdict
from collections.abc import Iterable

from .models import SchematicBlock, SchematicGraph, SchematicPin

MAX_COLUMN_HEIGHT = 820.0
PIN_ROW_HEIGHT = 24.0
PIN_HEADER_HEIGHT = 52.0
BLOCK_GAP = 28.0
MARGIN = 36.0
CHANNEL_MARGIN = 18.0
TRACK_PITCH = 9.0
MIN_COLUMN_GAP = 100.0


def _instance_depths(instances: list[SchematicBlock], edges: Iterable[tuple[str, str]]) -> dict[str, int]:
    positions = {block.block_id: index for index, block in enumerate(instances)}
    successors: dict[str, set[str]] = {block_id: set() for block_id in positions}
    for source, destination in edges:
        if source in successors and destination in successors:
            successors[source].add(destination)
    children_by_node = {node: sorted(children, key=positions.__getitem__) for node, children in successors.items()}

    # Ignore DFS back edges. The remaining edges form a DAG even when RTL feeds back.
    active = set()
    finished = set()
    order = []
    forward: dict[str, list[str]] = defaultdict(list)
    for root in successors:
        if root in finished:
            continue
        active.add(root)
        stack = [(root, iter(children_by_node[root]))]
        while stack:
            node, children = stack[-1]
            child = next(children, None)
            if child is None:
                stack.pop()
                active.remove(node)
                finished.add(node)
                order.append(node)
            elif child not in active:
                forward[node].append(child)
                if child not in finished:
                    active.add(child)
                    stack.append((child, iter(children_by_node[child])))

    depths = dict.fromkeys(successors, 1)
    for node in reversed(order):
        for child in forward[node]:
            depths[child] = max(depths[child], depths[node] + 1)
    return depths


def _size_block(block: SchematicBlock) -> None:
    left = [pin.display_label for pin in block.pins if pin.side == "left"]
    right = [pin.display_label for pin in block.pins if pin.side == "right"]
    label_width = 56.0 + 9.0 * (max(map(len, left), default=0) + max(map(len, right), default=0))
    header_width = 44.0 + 10.0 * max(len(block.title), len(block.subtitle))
    block.width = max(200.0, label_width, header_width)
    block.height = max(80.0, PIN_HEADER_HEIGHT + PIN_ROW_HEIGHT * max(len(left), len(right)))


def pin_channel(pin: SchematicPin, block: SchematicBlock) -> int:
    """Index a channel by the column on its left, including the outer channels."""
    return block.column - int(pin.side == "left")


def layout_graph(graph: SchematicGraph, instance_edges: Iterable[tuple[str, str]]) -> None:
    instances = [block for block in graph.blocks if block.kind == "INSTANCE"]
    depths = _instance_depths(instances, instance_edges)
    layers: dict[int, list[SchematicBlock]] = defaultdict(list)
    for block in graph.blocks:
        _size_block(block)
        if block.kind == "INSTANCE":
            layers[depths[block.block_id]].append(block)

    columns = [[block for block in graph.blocks if block.kind in ("TOP_INPUT", "TOP_INOUT")]]
    for depth in sorted(layers):
        column: list[SchematicBlock] = []
        height = 0.0
        for block in layers[depth]:
            if column and height + BLOCK_GAP + block.height > MAX_COLUMN_HEIGHT:
                columns.append(column)
                column = []
                height = 0.0
            height += (BLOCK_GAP if column else 0.0) + block.height
            column.append(block)
        columns.append(column)
    columns.append([block for block in graph.blocks if block.kind == "TOP_OUTPUT"])

    blocks_by_id = {block.block_id: block for block in graph.blocks}
    for index, column in enumerate(columns):
        for block in column:
            block.column = index

    track_counts: dict[int, int] = defaultdict(int)
    for wire in graph.wires:
        for endpoint in (wire.source, wire.destination):
            pin = graph.pins_by_endpoint[endpoint]
            track_counts[pin_channel(pin, blocks_by_id[pin.owner_id])] += 1

    x = MARGIN
    for index, column in enumerate(columns):
        y = MARGIN
        for block in column:
            block.x, block.y = x, y
            rows = {"left": 0, "right": 0}
            for pin in block.pins:
                pin.x = x if pin.side == "left" else x + block.width
                pin.y = y + PIN_HEADER_HEIGHT + (rows[pin.side] + 0.5) * PIN_ROW_HEIGHT
                rows[pin.side] += 1
            y += block.height + BLOCK_GAP
        gap = max(MIN_COLUMN_GAP, 2 * CHANNEL_MARGIN + TRACK_PITCH * track_counts[index])
        x += max((block.width for block in column), default=0.0) + gap
