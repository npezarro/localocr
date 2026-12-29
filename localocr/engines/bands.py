"""Cut very tall images (scrolling screenshots, receipts) into bands at blank rows.

Every engine shrinks a page to a maximum size, so a 1000 x 12000 screenshot sent whole comes
back as an unreadable strip. Bands keep the text at full size."""

RATIO = 2.2  # taller than this many widths: cut
MIN_WIDTH = 700  # narrow images are measured against this instead of their own width


def split(image):
    """-> [(top offset, image)], one entry when there's nothing to cut."""
    width, height = image.size
    target = int(1.4 * max(width, MIN_WIDTH))
    if height <= RATIO * max(width, MIN_WIDTH):
        return [(0, image)]
    import numpy as np

    grey = np.asarray(image.convert("L")).astype("int16")
    # A row crossing no text is nearly flat: few big jumps between neighbouring pixels.
    busy = (np.abs(np.diff(grey, axis=1)) > 24).sum(axis=1)
    out, top = [], 0
    while height - top > RATIO * max(width, MIN_WIDTH):
        lo, hi = top + target // 2, min(height, top + target + target // 2)
        cut = _blank_row(busy[lo:hi], target - target // 2)
        out.append((top, image.crop((0, top, width, lo + cut))))
        top = lo + cut
    out.append((top, image.crop((0, top, width, height))))
    return out


def _blank_row(busy, want):
    """Middle of the blank stretch nearest ``want``; the calmest row when nothing is blank."""
    import numpy as np

    limit = busy.min() + max(2, 0.02 * (busy.max() - busy.min()))
    blank = np.flatnonzero(busy <= limit)
    runs = np.split(blank, np.flatnonzero(np.diff(blank) > 1) + 1)
    longest = max(len(r) for r in runs)
    runs = [r for r in runs if len(r) >= min(6, longest)]
    best = min(runs, key=lambda r: abs(int(r[len(r) // 2]) - want))
    return max(1, int(best[len(best) // 2]))
