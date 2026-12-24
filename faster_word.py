"""
faster_word.py: the same Word documents from pdf2docx, in a fraction of the time.

On a page with a dense table, pdf2docx asks "do these two line up?" separately for every pair of lines, and python-docx
rebuilds the list of cells every time one cell is written. Here the pairs are worked out in one go, and the list of cells is
remembered until cells are merged. The rules are the library's own, so the documents do not change.

Each replacement is tied to the exact library code it was written for. If an update changes that code, the library's own
version is used instead: slower, but right.
"""
import functools
import hashlib
import inspect
import sys

SMALL = 24            # below this many items the library's own loop is quick enough

# The library code these replacements were written for (pdf2docx 0.5.13, python-docx 1.2.0)
WRITTEN_FOR = {
    'columns': '1c0568d71a52bffc',
    'rows': '1f7cfa17e0913839',
    'shapes': 'b6e961c7ded950fa',
    'filling': 'af4260b3438aa1f4',
    'overlaps': '6ea160bee4850b72',
    'cells': 'd413fcaa9271b210',
}

_applied = None


def _fingerprint(*functions):
    return hashlib.sha256('\n'.join(inspect.getsource(f) for f in functions).encode()).hexdigest()[:16]


def _corners(rects):
    import numpy as np
    return np.array([(r.x0, r.y0, r.x1, r.y1) for r in rects], dtype=float).reshape(-1, 4)


def _connected(collection, matches):
    """Collection.group, for pairs already worked out. matches[i, j] answers fun(instance i, instance j), for i before j."""
    import numpy as np
    from pdf2docx.common.algorithm import graph_bfs
    pairs = np.triu(matches, 1)
    pairs = pairs | pairs.T
    # filled in rising order, as the library does, because the order decides how the members of a group are listed
    neighbours = [set(np.flatnonzero(row).tolist()) for row in pairs]
    items = collection._instances
    return [collection.__class__([items[i] for i in group]) for group in graph_bfs(neighbours)]


def _aligned(collection, factor, text_direction, sideways):
    """Element.vertically_align_with (sideways=0) or horizontally_align_with (sideways=1) for every pair."""
    import numpy as np
    items = collection._instances
    box = _corners([e.bbox for e in items])
    real = np.array([bool(e) for e in items])
    axis = np.array([1 - sideways if text_direction and e.is_vertical_text else sideways for e in items])
    matches = np.zeros((len(items), len(items)), dtype=bool)
    for idx in (0, 1):
        mine = np.flatnonzero(axis == idx)                  # the first of the two decides the direction
        if not mine.size:
            continue
        low, high = box[:, idx], box[:, idx + 2]
        length = high - low
        first, second = length[mine][:, None], length[None, :]
        span = np.maximum(high[mine][:, None], high[None, :]) - np.minimum(low[mine][:, None], low[None, :])
        matches[mine] = first + second - span + 1e-3 >= factor * np.minimum(first, second)
    return matches & real[:, None] & real[None, :]


def _grouping(original, sideways):
    @functools.wraps(original)
    def grouped(self, factor=0.0, sorted=True, text_direction=False):
        if len(self._instances) < SMALL:
            return original(self, factor, sorted, text_direction)
        groups = _connected(self, _aligned(self, factor, text_direction, sideways))
        if sorted:
            turned = text_direction and self.is_vertical_text
            idx = (0 if turned else 1) if sideways else (3 if turned else 0)
            groups.sort(key=lambda group: group.bbox[idx])
        return groups
    return grouped


def _touching(shapes, margin):
    """Same colour, and the first touches the second once that is grown by the margin, for every pair."""
    import numpy as np
    from pymupdf import Rect
    a = _corners([s.bbox for s in shapes])
    b = _corners([s.get_expand_bbox(margin) for s in shapes])
    known = {}
    colour = np.array([known.setdefault(s.color, len(known)) for s in shapes])
    solid_a = np.array([not s.bbox.is_empty and not s.bbox.is_infinite for s in shapes])
    solid_b = np.array([not r.is_empty and not r.is_infinite for r in map(Rect, b.tolist())])
    return ((colour[:, None] == colour[None, :]) & solid_a[:, None] & solid_b[None, :]
            & (a[:, None, 0] < b[None, :, 2]) & (b[None, :, 0] < a[:, None, 2])
            & (a[:, None, 1] < b[None, :, 3]) & (b[None, :, 1] < a[:, None, 3]))


def _merging(original):
    @functools.wraps(original)
    def merge_shapes(shapes):
        from pdf2docx.common import constants
        from pdf2docx.common.Collection import Collection
        from pdf2docx.common.share import RectType
        normal = [s for s in shapes if not s.is_determined]
        if len(normal) < SMALL:
            return original(shapes)
        merged = []
        for group in _connected(Collection(normal), _touching(normal, constants.TINY_DIST)):
            whole = group.bbox.get_area()
            parts = sum(shape.bbox.get_area() for shape in group)
            if parts / whole >= constants.FACTOR_ALMOST:
                merged.append(group[0].update_bbox(group.bbox))
            else:
                merged.extend(group)
        merged.extend(s for s in shapes if s.equal_to_type(RectType.HYPERLINK))
        return merged
    return merge_shapes


def _near(a, b):
    """Boxes that touch, or almost do, for every pair. Only a first look: the library's own rule still decides on these."""
    return ((a[:, None, 0] <= b[None, :, 2] + 1) & (b[None, :, 0] <= a[:, None, 2] + 1)
            & (a[:, None, 1] <= b[None, :, 3] + 1) & (b[None, :, 1] <= a[:, None, 3] + 1))


def _filling(original):
    @functools.wraps(original)
    def assign_blocks(self, blocks):
        import numpy as np
        cells = [cell for row in self._rows for cell in row if cell]
        if len(blocks) < SMALL or not cells:
            return original(self, blocks)
        for cell, near in zip(cells, _near(_corners([c.bbox for c in cells]), _corners([b.bbox for b in blocks]))):
            cell.assign_blocks([blocks[i] for i in np.flatnonzero(near)])
    return assign_blocks


def _thinning(original):
    @functools.wraps(original)
    def remove_overlapped_lines(self, line_overlap_threshold):
        import logging
        import numpy as np
        items = self._instances
        if len(items) < SMALL:
            return original(self, line_overlap_threshold)
        box = _corners([e.bbox for e in items])
        matches = np.zeros((len(items), len(items)), dtype=bool)
        for i, j in np.argwhere(np.triu(_near(box, box), 1)).tolist():
            matches[i, j] = bool(items[i].get_main_bbox(items[j], threshold=line_overlap_threshold))
        for group in _connected(self, matches):
            if len(group) > 1:                              # keep only the line with the largest area
                for line in sorted(group, key=lambda line: line.bbox.get_area())[:-1]:
                    logging.warning('Ignore Line "%s" due to overlap', line.text)
                    line.update_bbox((0, 0, 0, 0))
        return self
    return remove_overlapped_lines


def _remember_cells(TableBlock, Table, Cell):
    """While pdf2docx fills in a table, keep its list of cells. Only merging changes which cells there are."""
    fill, cells, merge = TableBlock.make_docx, Table._cells.fget, Cell.merge

    @functools.wraps(fill)
    def make_docx(self, table):
        table._known_cells = None
        try:
            return fill(self, table)
        finally:
            del table._known_cells

    @functools.wraps(cells)
    def _cells(self):
        if '_known_cells' not in self.__dict__:
            return cells(self)
        if self._known_cells is None:
            self._known_cells = cells(self)
        return self._known_cells

    @functools.wraps(merge)
    def merged(self, other_cell):
        try:
            return merge(self, other_cell)
        finally:
            if '_known_cells' in getattr(self._parent, '__dict__', {}):
                self._parent._known_cells = None

    TableBlock.make_docx, Table._cells, Cell.merge = make_docx, property(_cells), merged


def apply():
    """Put the quicker versions in place, once. Returns the names of those in use."""
    global _applied
    if _applied is not None:
        return _applied
    _applied = []
    from docx.table import Table, _Cell
    from pdf2docx.common.algorithm import graph_bfs
    from pdf2docx.common.Collection import Collection
    from pdf2docx.common.Element import Element
    from pdf2docx.layout.Blocks import Blocks
    from pdf2docx.layout.Layout import Layout
    from pdf2docx.shape.Shapes import Shapes
    from pdf2docx.table.TableBlock import TableBlock

    def columns():
        Collection.group_by_columns = _grouping(Collection.group_by_columns, 0)

    def rows():
        Collection.group_by_rows = _grouping(Collection.group_by_rows, 1)

    def shapes():
        Shapes._merge_shapes = staticmethod(_merging(Shapes._merge_shapes))

    def filling():
        TableBlock.assign_blocks = _filling(TableBlock.assign_blocks)

    def overlaps():
        Blocks._remove_overlapped_lines = _thinning(Blocks._remove_overlapped_lines)

    for name, install, code in (
        ('columns', columns, (Collection.group, graph_bfs, Collection.group_by_columns, Element.vertically_align_with, Element.__bool__)),
        ('rows', rows, (Collection.group, graph_bfs, Collection.group_by_rows, Element.horizontally_align_with, Element.__bool__)),
        ('shapes', shapes, (Collection.group, graph_bfs, Shapes._merge_shapes, Element.get_expand_bbox)),
        ('filling', filling, (TableBlock.assign_blocks, Layout.assign_blocks, Layout._assign_block, Element.contains)),
        ('overlaps', overlaps, (Collection.group, graph_bfs, Blocks._remove_overlapped_lines, Element.get_main_bbox)),
        ('cells', lambda: _remember_cells(TableBlock, Table, _Cell), (TableBlock.make_docx, Table._cells.fget, _Cell.merge)),
    ):
        if _fingerprint(*code) == WRITTEN_FOR.get(name):
            install()
            _applied.append(name)
        else:
            print(f'faster_word: the library changed, so "{name}" uses its own slower code ({_fingerprint(*code)})', file=sys.stderr)
    return _applied
