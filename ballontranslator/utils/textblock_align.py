"""Automatic de-overlapping and alignment for page TextBlocks."""

from __future__ import annotations

import math
import os.path as osp
from typing import TYPE_CHECKING, Dict, List, Optional, Sequence, Tuple

from PIL import Image

from .config import AutoAlignConfig
from .logger import logger as LOGGER
from .textblock import TextBlock

if TYPE_CHECKING:
    from .proj_imgtrans import ProjImgTrans

_DAMPING = 0.85
_ALIGN_PROXIMITY_EXTRA = 40.0


def get_block_rect(blk: TextBlock) -> List[int]:
    """Return the block's logical `[x, y, w, h]` rectangle in page coordinates.

    >>> blk = TextBlock(xyxy=[10, 20, 110, 80], _bounding_rect=[10, 20, 100, 60])
    >>> get_block_rect(blk)
    [10, 20, 100, 60]
    """
    if blk._bounding_rect is not None:
        return [int(v) for v in blk._bounding_rect]
    if blk.bubble_layout and blk.bubble_shape is not None:
        return [int(v) for v in blk.bubble_shape.frame]
    return [int(v) for v in blk.bounding_rect()]


def _block_aabb(rect: Sequence[float], angle: float) -> List[float]:
    """Compute the axis-aligned bounding box `[x, y, w, h]` for a rotated rect."""
    x, y, w, h = float(rect[0]), float(rect[1]), float(rect[2]), float(rect[3])
    if not angle:
        return [x, y, w, h]
    rad = math.radians(angle)
    cos_a = abs(math.cos(rad))
    sin_a = abs(math.sin(rad))
    aabb_w = w * cos_a + h * sin_a
    aabb_h = w * sin_a + h * cos_a
    aabb_x = x + (w - aabb_w) * 0.5
    aabb_y = y + (h - aabb_h) * 0.5
    return [aabb_x, aabb_y, aabb_w, aabb_h]


def _clamp_bounds(
    w: float,
    h: float,
    page_size: Optional[Tuple[int, int]],
    page_margin: int,
) -> Optional[Tuple[float, float, float, float]]:
    if page_size is None:
        return None
    im_w, im_h = page_size
    if im_w <= 0 or im_h <= 0:
        return None
    mx = float(page_margin) if w + 2 * page_margin <= im_w else 0.0
    my = float(page_margin) if h + 2 * page_margin <= im_h else 0.0
    min_x = mx
    max_x = max(min_x, im_w - mx - w)
    min_y = my
    max_y = max(min_y, im_h - my - h)
    return min_x, max_x, min_y, max_y


def _clamp_rect(
    rect: List[float],
    page_size: Optional[Tuple[int, int]],
    page_margin: int,
) -> None:
    bounds = _clamp_bounds(rect[2], rect[3], page_size, page_margin)
    if bounds is None:
        return
    min_x, max_x, min_y, max_y = bounds
    rect[0] = min(max(rect[0], min_x), max_x)
    rect[1] = min(max(rect[1], min_y), max_y)


def _overlaps_any(
    idx: int,
    candidate_x: float,
    candidate_y: float,
    rects: Sequence[List[float]],
    min_gap: float,
    skip_idx: int = -1,
) -> bool:
    w_i, h_i = rects[idx][2], rects[idx][3]
    cx_i = candidate_x + w_i * 0.5
    cy_i = candidate_y + h_i * 0.5
    for k, rect_k in enumerate(rects):
        if k == idx or k == skip_idx:
            continue
        cx_k = rect_k[0] + rect_k[2] * 0.5
        cy_k = rect_k[1] + rect_k[3] * 0.5
        req_x = (w_i + rect_k[2]) * 0.5 + min_gap
        req_y = (h_i + rect_k[3]) * 0.5 + min_gap
        if abs(cx_k - cx_i) < req_x and abs(cy_k - cy_i) < req_y:
            return True
    return False


def _align_nearby_axes(
    rects: List[List[float]],
    config: AutoAlignConfig,
    page_size: Optional[Tuple[int, int]],
) -> None:
    n = len(rects)
    tol = float(config.align_tolerance)
    min_gap = float(config.min_gap)
    max_sep = min_gap + _ALIGN_PROXIMITY_EXTRA

    for i in range(n):
        for j in range(i + 1, n):
            ri, rj = rects[i], rects[j]
            cxi, cyi = ri[0] + ri[2] * 0.5, ri[1] + ri[3] * 0.5
            cxj, cyj = rj[0] + rj[2] * 0.5, rj[1] + rj[3] * 0.5

            # Vertically stacked pair -> align horizontal centers if close.
            gap_y = abs(cyj - cyi) - (ri[3] + rj[3]) * 0.5
            if 0.0 <= gap_y <= max_sep and 0.0 < abs(cxj - cxi) <= tol:
                mean_cx = (cxi + cxj) * 0.5
                new_xi = mean_cx - ri[2] * 0.5
                new_xj = mean_cx - rj[2] * 0.5
                bi = _clamp_bounds(ri[2], ri[3], page_size, config.page_margin)
                bj = _clamp_bounds(rj[2], rj[3], page_size, config.page_margin)
                in_bounds = (
                    (bi is None or (bi[0] <= new_xi <= bi[1]))
                    and (bj is None or (bj[0] <= new_xj <= bj[1]))
                )
                if (
                    in_bounds
                    and not _overlaps_any(i, new_xi, ri[1], rects, min_gap, skip_idx=j)
                    and not _overlaps_any(j, new_xj, rj[1], rects, min_gap, skip_idx=i)
                ):
                    ri[0] = new_xi
                    rj[0] = new_xj
                    continue

            # Horizontally adjacent pair -> align vertical centers if close.
            gap_x = abs(cxj - cxi) - (ri[2] + rj[2]) * 0.5
            if 0.0 <= gap_x <= max_sep and 0.0 < abs(cyj - cyi) <= tol:
                mean_cy = (cyi + cyj) * 0.5
                new_yi = mean_cy - ri[3] * 0.5
                new_yj = mean_cy - rj[3] * 0.5
                bi = _clamp_bounds(ri[2], ri[3], page_size, config.page_margin)
                bj = _clamp_bounds(rj[2], rj[3], page_size, config.page_margin)
                in_bounds = (
                    (bi is None or (bi[2] <= new_yi <= bi[3]))
                    and (bj is None or (bj[2] <= new_yj <= bj[3]))
                )
                if (
                    in_bounds
                    and not _overlaps_any(i, ri[0], new_yi, rects, min_gap, skip_idx=j)
                    and not _overlaps_any(j, rj[0], new_yj, rects, min_gap, skip_idx=i)
                ):
                    ri[1] = new_yi
                    rj[1] = new_yj


def _pack_1d(
    ideals: Sequence[float],
    sizes: Sequence[float],
    gap: float,
) -> List[float]:
    """Pack 1D intervals `[pos, pos + size]` without overlap, centered near `ideals`."""
    n = len(ideals)
    if n == 0:
        return []
    pos = [0.0] * n
    pos[0] = ideals[0]
    for k in range(1, n):
        pos[k] = max(ideals[k], pos[k - 1] + sizes[k - 1] + gap)
    avg_shift = sum(ideals[k] - pos[k] for k in range(n)) / n
    if avg_shift:
        pos = [p + avg_shift for p in pos]
    return pos


def _block_anchor(blk: TextBlock, aabb: Sequence[float]) -> Tuple[float, float]:
    """Return `(ox, oy)` anchor point for a block (its origin or current center)."""
    if blk.origin_point is not None and len(blk.origin_point) >= 2:
        return float(blk.origin_point[0]), float(blk.origin_point[1])
    detected = blk.detected_origin_point()
    if detected is not None and len(detected) >= 2:
        return float(detected[0]), float(detected[1])
    return float(aabb[0]) + float(aabb[2]) * 0.5, float(aabb[1]) + float(aabb[3]) * 0.5


def _segments_intersect(
    a1: Tuple[float, float],
    a2: Tuple[float, float],
    b1: Tuple[float, float],
    b2: Tuple[float, float],
) -> bool:
    """Return True if closed 2D segments `a1-a2` and `b1-b2` properly intersect."""
    def _cross(o: Tuple[float, float], p: Tuple[float, float], q: Tuple[float, float]) -> float:
        return (p[0] - o[0]) * (q[1] - o[1]) - (p[1] - o[1]) * (q[0] - o[0])

    d1 = _cross(b1, b2, a1)
    d2 = _cross(b1, b2, a2)
    d3 = _cross(a1, a2, b1)
    d4 = _cross(a1, a2, b2)
    return ((d1 > 0 and d2 < 0) or (d1 < 0 and d2 > 0)) and (
        (d3 > 0 and d4 < 0) or (d3 < 0 and d4 > 0)
    )


def _pointer_attach_point(rect: Sequence[float], edge: str) -> Tuple[float, float]:
    """Return the box-edge midpoint facing the image for `edge`."""
    x, y, w, h = float(rect[0]), float(rect[1]), float(rect[2]), float(rect[3])
    if edge == 'left':
        return x + w, y + h * 0.5
    if edge == 'right':
        return x, y + h * 0.5
    if edge == 'top':
        return x + w * 0.5, y + h
    return x + w * 0.5, y


def _pack_outside_groups(
    groups: Dict[str, List[int]],
    orig_rects: Sequence[Sequence[float]],
    anchors: Sequence[Tuple[float, float]],
    im_w: float,
    im_h: float,
    margin: float,
    gap: float,
) -> List[List[float]]:
    """Pack all 4 edge groups and resolve corner overlaps."""
    placed: List[List[float]] = [list(r) for r in orig_rects]

    for edge in ('left', 'right'):
        group = groups[edge]
        if not group:
            continue
        ideals = [anchors[p][1] - orig_rects[p][3] * 0.5 for p in group]
        heights = [orig_rects[p][3] for p in group]
        ys = _pack_1d(ideals, heights, gap)
        for p, y in zip(group, ys):
            w = orig_rects[p][2]
            placed[p][0] = (-margin - w) if edge == 'left' else (im_w + margin)
            placed[p][1] = y

    for edge in ('top', 'bottom'):
        group = groups[edge]
        if not group:
            continue
        ideals = [anchors[p][0] - orig_rects[p][2] * 0.5 for p in group]
        widths = [orig_rects[p][2] for p in group]
        xs = _pack_1d(ideals, widths, gap)
        for p, x in zip(group, xs):
            h = orig_rects[p][3]
            placed[p][0] = x
            placed[p][1] = (-margin - h) if edge == 'top' else (im_h + margin)

    # Resolve any corner overlaps between horizontal (top/bottom) and vertical (left/right) stacks.
    side_positions = groups['left'] + groups['right']
    for edge in ('top', 'bottom'):
        for p in groups[edge]:
            rp = placed[p]
            for sp in side_positions:
                rs = placed[sp]
                overlap_x = rp[0] < rs[0] + rs[2] + gap and rp[0] + rp[2] + gap > rs[0]
                overlap_y = rp[1] < rs[1] + rs[3] + gap and rp[1] + rp[3] + gap > rs[1]
                if overlap_x and overlap_y:
                    if edge == 'top':
                        rp[1] = min(rp[1], rs[1] - gap - rp[3])
                    else:
                        rp[1] = max(rp[1], rs[1] + rs[3] + gap)

    return placed


def _count_pointer_crossings(
    groups: Dict[str, List[int]],
    placed: Sequence[Sequence[float]],
    anchors: Sequence[Tuple[float, float]],
) -> Tuple[int, float]:
    """Return `(crossing_count, total_pointer_length)` for all placed boxes."""
    segments: List[Tuple[Tuple[float, float], Tuple[float, float]]] = []
    total_len = 0.0
    for edge, group in groups.items():
        for p in group:
            pt = _pointer_attach_point(placed[p], edge)
            anc = anchors[p]
            segments.append((pt, anc))
            total_len += math.hypot(pt[0] - anc[0], pt[1] - anc[1])

    crossings = 0
    m = len(segments)
    for i in range(m):
        a1, a2 = segments[i]
        for j in range(i + 1, m):
            b1, b2 = segments[j]
            if _segments_intersect(a1, a2, b1, b2):
                crossings += 1
    return crossings, total_len


def _compute_outside_align_deltas(
    blocks: Sequence[TextBlock],
    config: AutoAlignConfig,
    page_size: Tuple[int, int],
) -> Dict[int, Tuple[int, int]]:
    """Place blocks outside all 4 edges of `page_size` without overlap or tangled pointers.

    Each block is assigned to the edge nearest its origin point, sorted along
    that edge, packed with `min_gap`, and untangled via 2-opt crossing removal.
    """
    im_w, im_h = float(page_size[0]), float(page_size[1])
    if im_w <= 0 or im_h <= 0:
        return {}

    active_indices: List[int] = []
    orig_rects: List[List[float]] = []
    anchors: List[Tuple[float, float]] = []

    for idx, blk in enumerate(blocks):
        rect = get_block_rect(blk)
        if rect[2] <= 0 or rect[3] <= 0:
            continue
        aabb = _block_aabb(rect, blk.angle)
        active_indices.append(idx)
        orig_rects.append(list(aabb))
        anchors.append(_block_anchor(blk, aabb))

    if not active_indices:
        return {}

    margin = float(config.outside_margin)
    gap = float(config.min_gap)
    target_w = float(config.outside_box_width)

    # Expand narrow boxes to target_w BEFORE packing so placement
    # positions account for the final horizontal rectangle size.
    working_rects: List[List[float]] = []
    for pos, blk_idx in enumerate(active_indices):
        r = list(orig_rects[pos])
        if r[2] < target_w and r[3] > 0:
            # Estimate new height: scale proportionally to width increase,
            # so text wraps into more lines but each line is wider.
            ratio = r[2] / target_w if target_w > 0 else 1.0
            r[2] = target_w
            # Rough height re-estimate: text area ~ constant, so h ≈ h * ratio.
            # Clamp to at least original height so it never shrinks below original.
            r[3] = max(r[3], r[3] * ratio)
        working_rects.append(r)

    groups: Dict[str, List[int]] = {'left': [], 'right': [], 'top': [], 'bottom': []}
    edge_of: Dict[int, str] = {}
    for pos, (ox, oy) in enumerate(anchors):
        if config.outside_top_bottom_only:
            edge = 'top' if oy <= im_h / 2.0 else 'bottom'
        else:
            dists = (
                (max(0.0, ox), 'left'),
                (max(0.0, im_w - ox), 'right'),
                (max(0.0, oy), 'top'),
                (max(0.0, im_h - oy), 'bottom'),
            )
            _, edge = min(dists, key=lambda d: d[0])
        groups[edge].append(pos)
        edge_of[pos] = edge

    for edge in ('left', 'right'):
        groups[edge].sort(key=lambda p: (anchors[p][1], anchors[p][0]))
    for edge in ('top', 'bottom'):
        groups[edge].sort(key=lambda p: (anchors[p][0], anchors[p][1]))

    placed = _pack_outside_groups(groups, working_rects, anchors, im_w, im_h, margin, gap)

    # 2-opt untangling pass: swap intersecting pairs on the same edge, or move
    # a crossing box to an adjacent edge when that reduces crossings/length.
    best_score = _count_pointer_crossings(groups, placed, anchors)
    max_passes = min(30, len(active_indices) * 3)
    for _ in range(max_passes):
        if best_score[0] == 0:
            break
        improved = False

        # 1. Try swapping adjacent/intersecting pairs within the same edge.
        for edge, group in groups.items():
            for i in range(len(group)):
                for j in range(i + 1, len(group)):
                    pi, pj = group[i], group[j]
                    if not _segments_intersect(
                        _pointer_attach_point(placed[pi], edge),
                        anchors[pi],
                        _pointer_attach_point(placed[pj], edge),
                        anchors[pj],
                    ):
                        continue
                    group[i], group[j] = group[j], group[i]
                    cand_placed = _pack_outside_groups(
                        groups, working_rects, anchors, im_w, im_h, margin, gap
                    )
                    cand_score = _count_pointer_crossings(groups, cand_placed, anchors)
                    if cand_score < best_score:
                        placed = cand_placed
                        best_score = cand_score
                        improved = True
                        break
                    group[i], group[j] = group[j], group[i]
                if improved:
                    break
            if improved:
                break

        if improved:
            continue

        # 2. Try moving one endpoint of a cross-edge intersection to the other's edge.
        all_pos = list(range(len(active_indices)))
        for i in range(len(all_pos)):
            pi = all_pos[i]
            ei = edge_of[pi]
            for j in range(i + 1, len(all_pos)):
                pj = all_pos[j]
                ej = edge_of[pj]
                if ei == ej:
                    continue
                if not _segments_intersect(
                    _pointer_attach_point(placed[pi], ei),
                    anchors[pi],
                    _pointer_attach_point(placed[pj], ej),
                    anchors[pj],
                ):
                    continue
                for mover, src_edge, dst_edge in ((pi, ei, ej), (pj, ej, ei)):
                    src_idx = groups[src_edge].index(mover)
                    groups[src_edge].pop(src_idx)
                    groups[dst_edge].append(mover)
                    if dst_edge in ('left', 'right'):
                        groups[dst_edge].sort(key=lambda p: (anchors[p][1], anchors[p][0]))
                    else:
                        groups[dst_edge].sort(key=lambda p: (anchors[p][0], anchors[p][1]))
                    cand_placed = _pack_outside_groups(
                        groups, working_rects, anchors, im_w, im_h, margin, gap
                    )
                    cand_score = _count_pointer_crossings(groups, cand_placed, anchors)
                    if cand_score < best_score:
                        edge_of[mover] = dst_edge
                        placed = cand_placed
                        best_score = cand_score
                        improved = True
                        break
                    groups[dst_edge].remove(mover)
                    groups[src_edge].insert(src_idx, mover)
                if improved:
                    break
            if improved:
                break

        if not improved:
            break

    deltas: Dict[int, Tuple[int, int]] = {}
    for pos, blk_idx in enumerate(active_indices):
        dx = int(round(placed[pos][0] - orig_rects[pos][0]))
        dy = int(round(placed[pos][1] - orig_rects[pos][1]))
        if dx != 0 or dy != 0:
            deltas[blk_idx] = (dx, dy)
    return deltas


def compute_restore_inside_deltas(
    blocks: Sequence[TextBlock],
    page_size: Optional[Tuple[int, int]] = None,
    page_margin: int = 4,
) -> Dict[int, Tuple[int, int]]:
    """Compute `(dx, dy)` displacements to move blocks back to their `origin_point`."""
    deltas: Dict[int, Tuple[int, int]] = {}
    for idx, blk in enumerate(blocks):
        origin = blk.origin_point
        if origin is None or len(origin) < 2:
            origin = blk.detected_origin_point()
        if origin is None or len(origin) < 2:
            continue
        rect = get_block_rect(blk)
        if rect[2] <= 0 or rect[3] <= 0:
            continue
        aabb = _block_aabb(rect, blk.angle)
        target = [
            float(origin[0]) - aabb[2] * 0.5,
            float(origin[1]) - aabb[3] * 0.5,
            aabb[2],
            aabb[3],
        ]
        _clamp_rect(target, page_size, page_margin)
        dx = int(round(target[0] - aabb[0]))
        dy = int(round(target[1] - aabb[1]))
        if dx != 0 or dy != 0:
            deltas[idx] = (dx, dy)
    return deltas


def compute_auto_align_deltas(
    blocks: Sequence[TextBlock],
    config: AutoAlignConfig,
    page_size: Optional[Tuple[int, int]] = None,
) -> Dict[int, Tuple[int, int]]:
    """Compute integer `(dx, dy)` displacements to resolve overlaps and align blocks.

    >>> b1 = TextBlock(xyxy=[0, 0, 100, 50], _bounding_rect=[0, 0, 100, 50])
    >>> b2 = TextBlock(xyxy=[0, 30, 100, 80], _bounding_rect=[0, 30, 100, 50])
    >>> deltas = compute_auto_align_deltas([b1, b2], AutoAlignConfig(min_gap=10))
    >>> len(deltas) == 2
    True
    >>> (0 + deltas[0][1] + 50 + 10) <= (30 + deltas[1][1])
    True
    """
    if config.place_outside and page_size is not None:
        return _compute_outside_align_deltas(blocks, config, page_size)

    active_indices: List[int] = []
    orig_rects: List[List[float]] = []
    rects: List[List[float]] = []

    for idx, blk in enumerate(blocks):
        rect = get_block_rect(blk)
        if rect[2] <= 0 or rect[3] <= 0:
            continue
        aabb = _block_aabb(rect, blk.angle)
        active_indices.append(idx)
        orig_rects.append(list(aabb))
        rects.append(list(aabb))

    n = len(rects)
    if n == 0:
        return {}

    min_gap = float(config.min_gap)
    for _ in range(config.max_iterations):
        disp_x = [0.0] * n
        disp_y = [0.0] * n

        for i in range(n):
            ri = rects[i]
            cxi = ri[0] + ri[2] * 0.5
            cyi = ri[1] + ri[3] * 0.5
            for j in range(i + 1, n):
                rj = rects[j]
                cxj = rj[0] + rj[2] * 0.5
                cyj = rj[1] + rj[3] * 0.5

                delta_x = cxj - cxi
                delta_y = cyj - cyi
                req_x = (ri[2] + rj[2]) * 0.5 + min_gap
                req_y = (ri[3] + rj[3]) * 0.5 + min_gap
                pen_x = req_x - abs(delta_x)
                pen_y = req_y - abs(delta_y)

                if pen_x > 0.0 and pen_y > 0.0:
                    if pen_x < pen_y:
                        sign = 1.0 if delta_x >= 0.0 else -1.0
                        push = pen_x * 0.5
                        disp_x[i] -= sign * push
                        disp_x[j] += sign * push
                    else:
                        sign = 1.0 if delta_y >= 0.0 else -1.0
                        push = pen_y * 0.5
                        disp_y[i] -= sign * push
                        disp_y[j] += sign * push

        max_step = 0.0
        for i in range(n):
            step_x = disp_x[i] * _DAMPING
            step_y = disp_y[i] * _DAMPING
            prev_x, prev_y = rects[i][0], rects[i][1]
            rects[i][0] += step_x
            rects[i][1] += step_y
            _clamp_rect(rects[i], page_size, config.page_margin)
            max_step = max(
                max_step,
                abs(rects[i][0] - prev_x),
                abs(rects[i][1] - prev_y),
            )

        if max_step < 0.25:
            break

    if config.align_axes and config.align_tolerance > 0:
        _align_nearby_axes(rects, config, page_size)

    deltas: Dict[int, Tuple[int, int]] = {}
    for pos, blk_idx in enumerate(active_indices):
        dx = int(round(rects[pos][0] - orig_rects[pos][0]))
        dy = int(round(rects[pos][1] - orig_rects[pos][1]))
        if dx != 0 or dy != 0:
            deltas[blk_idx] = (dx, dy)
    return deltas


def apply_auto_align_to_blocks(
    blocks: Sequence[TextBlock],
    config: AutoAlignConfig,
    page_size: Optional[Tuple[int, int]] = None,
) -> int:
    """Apply de-overlap and alignment directly to a sequence of TextBlocks.

    When ``config.place_outside`` is True, also widens narrow horizontal blocks
    to ``config.outside_box_width`` so text wraps as a readable paragraph rather
    than one word per line.
    """
    deltas = compute_auto_align_deltas(blocks, config, page_size=page_size)
    target_w = float(config.outside_box_width) if config.place_outside else 0.0
    for idx, (dx, dy) in deltas.items():
        blk = blocks[idx]
        if blk._bounding_rect is None:
            blk._bounding_rect = get_block_rect(blk)
        blk.ensure_origin_point(blk._bounding_rect)
        if config.place_outside:
            blk.bubble_layout = False
            blk.fontformat.vertical = False
        # Widen block width in the data model so the textbox is wide enough
        # for paragraph-style wrapping when placed outside the image.
        if target_w > 0:
            r = blk._bounding_rect
            if r[2] < target_w:
                r[2] = target_w
        blk.adjust_pos(dx, dy)
    return len(deltas)


def resolve_project_page_size(
    proj: ProjImgTrans,
    imgname: str,
) -> Optional[Tuple[int, int]]:
    """Return `(width, height)` for a project page without decoding pixels when possible."""
    if imgname == proj.current_img and proj.img_array is not None:
        im_h, im_w = proj.img_array.shape[:2]
        return int(im_w), int(im_h)
    img_path = osp.join(proj.directory, imgname)
    if not osp.exists(img_path):
        return None
    try:
        with Image.open(img_path) as image:
            w, h = image.size
            return int(w), int(h)
    except Exception as exc:
        LOGGER.warning(f'Failed to read page dimensions for {imgname}: {exc}')
        return None


def apply_auto_align_to_project(
    proj: ProjImgTrans,
    config: AutoAlignConfig,
    page_names: Optional[Sequence[str]] = None,
) -> Tuple[int, int]:
    """Batch-apply auto-align across project pages.

    When ``config.reflow`` is enabled and a Qt application instance is active,
    uses ``reflow_blocks`` to widen narrow boxes and shrink colliding fonts;
    otherwise falls back to position-only ``apply_auto_align_to_blocks``.

    Returns `(changed_pages, changed_blocks)`.
    """
    use_reflow = False
    reflow_fn = None
    if config.reflow:
        try:
            from qtpy.QtWidgets import QApplication
            if QApplication.instance() is not None:
                from ballontranslator.ui.text_engine.editing.reflow_align import reflow_blocks
                reflow_fn = reflow_blocks
                use_reflow = True
        except Exception:
            use_reflow = False

    targets = list(page_names) if page_names is not None else list(proj.pages.keys())
    changed_pages = 0
    changed_blocks = 0
    for imgname in targets:
        blocks = proj.pages.get(imgname)
        if not blocks:
            continue
        page_size = resolve_project_page_size(proj, imgname)
        moved = (
            reflow_fn(blocks, config, page_size=page_size, apply_autolayout=config.apply_autolayout)
            if use_reflow and reflow_fn is not None
            else apply_auto_align_to_blocks(blocks, config, page_size=page_size)
        )
        if moved > 0:
            changed_pages += 1
            changed_blocks += moved
    return changed_pages, changed_blocks
