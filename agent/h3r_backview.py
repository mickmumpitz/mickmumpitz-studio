"""The back view of a character, cut from its character sheet (behind H3R_BACKVIEW, default off).

A character sheet's top row shows the full body, and its last panel is the view from the back (the pack's sheet prompt asks for
4 columns: front, three-quarter, profile, back; the cast sheets made so far came out as 3 columns: front, profile, back, with
thin lines between the panels and black bars at the sides). For a shot seen from behind, this panel can replace the
frontal portrait pair as the person's second reference (in a test, a back-view shot opened on ~2.2 s of a frontal face).
The panels are found in the picture itself (separator lines, dark or light; none found = 4 equal columns, as the prompt asks).
back_panel() returns (None, why) when the picture does not look like such a sheet; the shot then keeps its usual references."""
import os

import numpy as np
from PIL import Image

PAD = 0.05          # space kept around the figure, as a share of its height


def _content_cols(g):
    """First and last column that is not a black side bar."""
    cm = g.mean(axis=0)
    idx = np.where(cm > 0.5 * np.median(cm[cm > 25]))[0] if (cm > 25).any() else []
    return (int(idx[0]), int(idx[-1]) + 1) if len(idx) else (0, g.shape[1])


def _row_split(g, x0, x1):
    """The dark line between the two rows: the darkest row in the middle third, if it is clearly darker than its
    neighbourhood; else the middle."""
    h = g.shape[0]
    rm = g[:, x0:x1].mean(axis=1)
    lo, hi = h // 3, 2 * h // 3
    d = max(6, int(0.006 * h))
    # a dark line: dark across nearly the whole width and darker than the rows just above and below (a band of dark hair in
    # the close-up row is not)
    dark_share = (g[lo:hi, x0:x1] < 0.55 * np.median(g[lo:hi, x0:x1])).mean(axis=1)
    ok = [lo + i for i in np.where(dark_share > 0.9)[0] if min(rm[lo + i - d], rm[lo + i + d]) > 1.5 * rm[lo + i]]
    if ok:
        return int(np.mean(ok))
    band = g[:, x0:x1].astype(np.float32)          # a light line: brighter than the rows just above and below in nearly every column
    side = np.minimum(band[lo - d:hi - d], band[lo + d:hi + d])
    share = ((band[lo:hi] - side) > 6).mean(axis=1)
    if share.max() > 0.92:
        return lo + int(np.argmax(share))
    return h // 2


def _col_splits(top, x0, x1):
    """Dark vertical separator lines in the top row band: columns much darker than the band's median. Returns the
    panel borders [x0, ..., x1]."""
    band = top[:, x0:x1].astype(np.float32)
    w = x1 - x0
    d = max(6, int(0.006 * w))
    colm = band.mean(axis=0)

    def runs(cand):
        out, run = [], []
        for c in list(cand) + [None]:
            if run and (c is None or c - run[-1] > 12):
                if run[-1] - run[0] <= max(3, int(0.015 * w)):
                    out.append(int(np.mean(run)))
                run = []
            if c is not None:
                run.append(c)
        return out
    # dark lines: dark over nearly the whole height of the row (dark clothes cover only part of it) and clearly darker than
    # the backdrop just left and right (the middle of a dark skirt is not)
    dark_share = (band < 0.55 * np.median(band)).mean(axis=0)
    lines = runs(c for c in np.where(dark_share > 0.9)[0] if d <= c < w - d and min(colm[c - d], colm[c + d]) > 1.8 * colm[c])
    if not lines:
        # light lines on a light backdrop: brighter than both neighbours in nearly every row
        side = np.minimum(band[:, :-2 * d], band[:, 2 * d:])
        light_share = ((band[:, d:-d] - side) > 6).mean(axis=0)
        lines = runs(c + d for c in np.where(light_share > 0.92)[0])
    lines = [x0 + c for c in lines if 0.1 * w < c < 0.9 * w]
    if not lines:                                  # a seamless sheet: 4 equal columns, as the sheet prompt asks
        lines = [x0 + w * k // 4 for k in (1, 2, 3)]
    return [x0] + lines + [x1]


def _figure_box(cell):
    """Box of the figure in a panel, found by its edges: a studio backdrop changes only slowly (lighter toward the floor,
    darker toward the sides), a person has outlines, folds and hair. Works on a 4x smaller grey copy; a column or row counts
    when a few percent of it are edge pixels."""
    h, w, _ = cell.shape
    small = np.asarray(Image.fromarray(cell).convert("L").resize((max(1, w // 4), max(1, h // 4)), Image.BILINEAR), np.float32)
    gx = np.abs(np.diff(small, axis=1))[:-1, :]
    gy = np.abs(np.diff(small, axis=0))[:, :-1]
    edge = (gx + gy) > 14
    sh, sw = edge.shape
    rows = np.where(edge.sum(axis=1) > 0.01 * sw)[0]
    cs = edge.sum(axis=0)
    cols = np.where((cs > 0.02 * sh) & (cs < 0.8 * sh))[0]      # an edge down the whole height is a separator line
    if len(rows) < 2 or len(cols) < 2:
        return None
    return int(cols[0]) * 4, int(rows[0]) * 4, min(w, (int(cols[-1]) + 2) * 4), min(h, (int(rows[-1]) + 2) * 4)


def back_panel(sheet_path, out_path):
    """Cut the last panel of the sheet's top row, tightened to the figure. Returns (out_path, info) or (None, why)."""
    try:
        im = Image.open(sheet_path).convert("RGB")
    except Exception as e:  # noqa: BLE001
        return None, f"the sheet could not be read ({e})"
    a = np.asarray(im)
    g = a.mean(axis=2)
    H, W = g.shape
    if not 1.3 <= W / H <= 2.2:
        return None, f"not a character sheet ({W}x{H})"
    x0, x1 = _content_cols(g)
    ys = _row_split(g, x0, x1)
    xs = _col_splits(g[:ys], x0, x1)
    if len(xs) - 1 not in (3, 4):
        return None, f"the top row has {len(xs) - 1} panels, not 3 or 4"
    m = max(6, int(0.02 * (xs[-1] - xs[-2])))              # stay clear of the separator lines and the side bar
    px0, px1, ye = xs[-2] + m, xs[-1] - m, ys - m
    cell = a[:ye, px0:px1]
    box = _figure_box(cell)
    if box is None:
        return None, "no figure in the back-view panel"
    bx0, by0, bx1, by1 = box
    fw, fh = bx1 - bx0, by1 - by0
    cw, ch = cell.shape[1], cell.shape[0]
    if fh < 0.6 * ch or fw > 0.85 * cw or fh / max(fw, 1) < 1.4:     # one standing figure, head to feet
        return None, f"the back-view panel does not hold one standing figure ({fw}x{fh} in a {cw}x{ch} panel)"
    pad = int(PAD * fh)
    left, right = max(px0, px0 + bx0 - pad), min(px1, px0 + bx1 + pad)
    top, bottom = max(0, by0 - pad), min(ye, by1 + pad)
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    im.crop((left, top, right, bottom)).save(out_path)
    return out_path, {"box": [left, top, right, bottom], "panel": [px0, 0, px1, ye], "panels": len(xs) - 1, "figure": [fw, fh]}


# H3R_BACKVIEW=d (in a test the opening face is one of the sheet's FACE panels shown as a reference card, mirrored, at the
# panel's own near-square aspect inside black bars). For a shot seen from behind, the sheet goes in with its top row only: the
# full-body views, the back included, no face panels, padded to the video's aspect with the sheet's own backdrop grey. The grid
# is measured on the sheet itself; when it cannot be found with confidence, body_row() says why and the shot keeps its refs.
def grey_pad(sheet_path, out_path):
    """H3R_SHEET_PAD=grey: the sheet with its black side bars filled with its own backdrop grey, same size. (None, why) when
    the sheet has no side bars (it is then sent as it is) or cannot be read. Calibration: 14 of 88 takes whose cast has a
    black-barred sheet opened pillarboxed, 0 of 44 without one."""
    try:
        im = Image.open(sheet_path).convert("RGB")
    except Exception as e:  # noqa: BLE001
        return None, f"the sheet could not be read ({e})"
    a = np.asarray(im)
    g = a.mean(axis=2)
    H, W = g.shape
    x0, x1 = _content_cols(g)
    if x0 <= 0.01 * W and x1 >= 0.99 * W:
        return None, "no side bars"
    ins = max(4, int(0.004 * W))
    c0, c1 = x0 + (ins if x0 > 0 else 0), x1 - (ins if x1 < W else 0)
    ys, _ = _row_line(g, x0, x1)
    grey = _backdrop_grey(a, x0, x1, ys)
    canvas = Image.new("RGB", (W, H), grey)
    canvas.paste(im.crop((c0, 0, c1, H)), (c0, 0))
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    canvas.save(out_path)
    return out_path, {"bars": [x0, W - x1], "grey": list(grey)}


def _row_line(g, x0, x1):
    """(y, True) for a separator line between the rows found in the picture; (h // 2, False) when none is found."""
    h = g.shape[0]
    y = _row_split(g, x0, x1)
    if y != h // 2:
        return y, True
    rm = g[:, x0:x1].mean(axis=1)                  # the fallback hit exactly the middle: was that a real line?
    d = max(6, int(0.006 * h))
    dark = (g[y, x0:x1] < 0.55 * np.median(g[h // 3:2 * h // 3, x0:x1])).mean() > 0.9 and min(rm[y - d], rm[y + d]) > 1.5 * rm[y]
    if dark:
        return y, True
    # a seamless grid (no separator lines, e.g. a sheet whose body row ends in a lighter floor): a brightness step between the
    # rows across nearly the whole width, anywhere from 30 % to 70 % of the height
    band = g[:, x0:x1].astype(np.float32)
    lo, hi = int(0.3 * h), int(0.7 * h)
    best_y, best = h // 2, 0.0
    for yy in range(lo, hi):
        above = band[yy - d:yy].mean(axis=0)
        below = band[yy + 1:yy + 1 + d].mean(axis=0)
        share = float((np.abs(below - above) > 8).mean())
        if share > best:
            best_y, best = yy, share
    return (best_y, True) if best > 0.85 else (h // 2, False)


def _backdrop_grey(a, x0, x1, ys):
    """The sheet's backdrop colour: the median of the top-row band's top strip and its panel borders (no figure there)."""
    top = a[: max(4, int(0.04 * ys)), x0:x1].reshape(-1, 3)
    return tuple(int(v) for v in np.median(top, axis=0))


def _even(xs):
    w = np.diff(xs)
    return len(w) in (3, 4) and w.max() / max(1, w.min()) < 1.25


def _col_steps(top, x0, x1):
    """Panel borders of a seamless grid: columns where the backdrop steps in brightness over nearly the whole row height
    (each panel has its own light). Returns [x0, ..., x1] with 3 or 4 even panels, or None."""
    band = top[:, x0:x1].astype(np.float32)
    w = x1 - x0
    d = max(6, int(0.004 * w))
    share = np.zeros(w)
    for c in range(d, w - d):
        share[c] = (np.abs(band[:, c:c + d].mean(axis=1) - band[:, c - d:c].mean(axis=1)) > 6).mean()
    for n in (4, 3):
        xs = [x0]
        for k in range(1, n):
            c0, c1 = int(w * (k / n - 0.06)), int(w * (k / n + 0.06))
            c = c0 + int(np.argmax(share[c0:c1]))
            if share[c] < 0.6:
                break
            xs.append(x0 + c)
        else:
            xs.append(x1)
            if _even(xs):
                return xs
    return None


def body_row(sheet_path, out_path, aspect=16 / 9):
    """The sheet's top row (full-body views) padded to `aspect` with its backdrop grey. Returns (out_path, info) or (None, why).
    Confident only when a separator line between the rows is found in the picture and every top-row panel holds one standing
    figure, head to feet, while the bottom row does not (close-ups)."""
    try:
        im = Image.open(sheet_path).convert("RGB")
    except Exception as e:  # noqa: BLE001
        return None, f"the sheet could not be read ({e})"
    a = np.asarray(im)
    g = a.mean(axis=2)
    H, W = g.shape
    if not 1.3 <= W / H <= 2.2:
        return None, f"not a character sheet ({W}x{H})"
    x0, x1 = _content_cols(g)
    ys, line = _row_line(g, x0, x1)
    if not line:
        return None, "no line between the sheet's rows found"
    if not 0.3 * H <= ys <= 0.7 * H:
        return None, f"the row line sits at {ys / H:.0%} of the height, not near the middle"
    def figures(xs):
        n_ = len(xs) - 1
        if n_ not in (3, 4):
            return None, f"the top row has {n_} panels, not 3 or 4"
        m_ = max(6, int(0.02 * (xs[1] - xs[0])))
        out = []
        for i in range(n_):
            cell = a[:ys - m_, xs[i] + m_:xs[i + 1] - m_]
            box = _figure_box(cell)
            if box is None:
                return None, f"top-row panel {i + 1} holds no figure"
            fw, fh = box[2] - box[0], box[3] - box[1]
            if fh < 0.6 * cell.shape[0] or fh / max(fw, 1) < 1.4:
                return None, f"top-row panel {i + 1} does not hold one standing figure ({fw}x{fh})"
            out.append([fw, fh])
        return out, None
    xs = _col_splits(g[:ys], x0, x1)        # separator lines (or 4 equal columns), as for the back view
    figs, why = figures(xs)
    if figs is None:                         # a seamless grid: the panels' own light steps
        xs2 = _col_steps(g[:ys], x0, x1)
        if xs2 is None:
            return None, why
        figs, why2 = figures(xs2)
        if figs is None:
            return None, why2
        xs = xs2
    n = len(xs) - 1
    m = max(6, int(0.02 * (xs[1] - xs[0])))
    low = a[ys + m:, x0:x1]                         # the bottom row must be close-ups: no standing figure in it
    lb = _figure_box(low[:, : max(1, (x1 - x0) // n)])
    if lb is not None and (lb[3] - lb[1]) / max(1, lb[2] - lb[0]) >= 1.4 and (lb[3] - lb[1]) >= 0.6 * low.shape[0]:
        return None, "the bottom row is not close-ups"
    grey = _backdrop_grey(a, x0, x1, ys)
    ins = max(4, int(0.004 * W))             # stay clear of a black side bar's soft edge
    row = im.crop((x0 + (ins if x0 > 0 else 0), 0, x1 - (ins if x1 < W else 0), ys - max(2, m // 3)))
    rw, rh = row.size
    if rw / rh < aspect:
        cw, ch = int(round(rh * aspect)), rh
    else:
        cw, ch = rw, int(round(rw / aspect))
    canvas = Image.new("RGB", (cw, ch), grey)
    canvas.paste(row, ((cw - rw) // 2, (ch - rh) // 2))
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    canvas.save(out_path)
    return out_path, {"row": [x0, 0, x1, ys], "panels": n, "figures": figs, "grey": list(grey), "size": [cw, ch],
                      "aspect": round(cw / ch, 3)}
