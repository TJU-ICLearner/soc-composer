"""Assign Manhattan routes in the gaps between columns and around blocks."""

from collections import defaultdict

from .layout import CHANNEL_MARGIN, MARGIN, TRACK_PITCH, pin_channel
from .models import SchematicGraph


def route_wires(graph: SchematicGraph) -> None:
    if not graph.wires:
        return

    blocks_by_id = {block.block_id: block for block in graph.blocks}
    column_left: dict[int, float] = {}
    column_right: dict[int, float] = {}
    for block in graph.blocks:
        column_left[block.column] = block.x
        right = block.x + block.width
        column_right[block.column] = max(column_right.get(block.column, right), right)

    next_track: dict[int, int] = defaultdict(int)

    def track_x(channel: int) -> float:
        lane = next_track[channel]
        next_track[channel] += 1
        # A left-facing pin can sit beside an empty first column.
        if channel in column_right:
            return column_right[channel] + CHANNEL_MARGIN + lane * TRACK_PITCH
        right = column_left[channel + 1]
        # Allocate from right to left when the other side of the channel is open.
        return right - CHANNEL_MARGIN - lane * TRACK_PITCH

    top = min(block.y for block in graph.blocks)
    bottom = max(block.y + block.height for block in graph.blocks)
    top_lane = top - CHANNEL_MARGIN
    bottom_lane = bottom + CHANNEL_MARGIN
    for wire in graph.wires:
        source = graph.pins_by_endpoint[wire.source]
        destination = graph.pins_by_endpoint[wire.destination]
        source_block = blocks_by_id[source.owner_id]
        dest_block = blocks_by_id[destination.owner_id]
        source_channel = pin_channel(source, source_block)
        dest_channel = pin_channel(destination, dest_block)
        source_track = track_x(source_channel)
        if source_block.column < dest_block.column and source_channel == dest_channel:
            bends = [(source_track, source.y), (source_track, destination.y)]
        else:
            # Cross intervening columns outside their occupied height, then enter
            # through the destination's own channel. This also clears feedback loops.
            dest_track = track_x(dest_channel)
            if source.y + destination.y <= top_lane + bottom_lane:
                corridor = top_lane
                top_lane -= TRACK_PITCH
            else:
                corridor = bottom_lane
                bottom_lane += TRACK_PITCH
            bends = [
                (source_track, source.y), (source_track, corridor),
                (dest_track, corridor), (dest_track, destination.y),
            ]

        points: list[tuple[float, float]] = []
        for point in [(source.x, source.y), *bends, (destination.x, destination.y)]:
            if not points or point != points[-1]:
                points.append(point)
        wire.points = points

    _add_route_margin(graph)


def _add_route_margin(graph: SchematicGraph) -> None:
    # Leave room above or to the left when routes use the outer channels.
    dx = max(0.0, MARGIN - min(x for wire in graph.wires for x, _ in wire.points))
    dy = max(0.0, MARGIN - min(y for wire in graph.wires for _, y in wire.points))
    if not (dx or dy):
        return
    for block in graph.blocks:
        block.x += dx
        block.y += dy
    for pin in graph.pins_by_endpoint.values():
        pin.x += dx
        pin.y += dy
    for wire in graph.wires:
        wire.points = [(x + dx, y + dy) for x, y in wire.points]
