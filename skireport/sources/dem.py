"""Ground elevation on the SNODAS 30-arc-second grid, from the USGS 3DEP elevation service. Fetched once and kept
next to this file, since the terrain doesn't change; a different grid fetches again."""
import struct
from pathlib import Path

import numpy as np

from .. import http

EXPORT = "https://elevation.nationalmap.gov/arcgis/rest/services/3DEPElevation/ImageServer/exportImage"
CACHE = Path(__file__).resolve().parent.parent / "data" / "dem-30s.npz"


def _tiff_floats(blob):
    """The pixels of an uncompressed little-endian 32-bit float TIFF, as a (rows, cols) array."""
    if blob[:4] != b"II*\0":
        raise ValueError("not a little-endian TIFF")
    ifd = struct.unpack_from("<I", blob, 4)[0]
    tags = {}
    for i in range(struct.unpack_from("<H", blob, ifd)[0]):
        tag, kind, count, value = struct.unpack_from("<HHII", blob, ifd + 2 + 12 * i)
        if kind == 3 and count == 1:
            value &= 0xFFFF
        tags[tag] = (kind, count, value)
    width, height = tags[256][2], tags[257][2]
    if tags.get(259, (0, 0, 1))[2] != 1:
        raise ValueError("compressed TIFF")

    def values(tag):
        kind, count, value = tags[tag]
        if count == 1:
            return [value]
        fmt = "<%d%s" % (count, "H" if kind == 3 else "I")
        return list(struct.unpack_from(fmt, blob, value))

    if 324 in tags:
        tw, th = tags[322][2], tags[323][2]
        across = -(-width // tw)
        out = np.empty((-(-height // th) * th, across * tw), np.float32)
        for k, (o, n) in enumerate(zip(values(324), values(325))):
            r, c = divmod(k, across)
            out[r * th:(r + 1) * th, c * tw:(c + 1) * tw] = np.frombuffer(blob, "<f4", tw * th, o).reshape(th, tw)
        return out[:height, :width].astype(float)
    data = b"".join(blob[o:o + n] for o, n in zip(values(273), values(279)))
    return np.frombuffer(data, "<f4", width * height).reshape(height, width).astype(float)


def _fetch(lats, lons):
    res = lats[0] - lats[1]
    bbox = f"{lons[0] - res / 2},{lats[-1] - res / 2},{lons[-1] + res / 2},{lats[0] + res / 2}"
    blob = http.get(EXPORT, params={
        "bbox": bbox, "bboxSR": 4326, "imageSR": 4326, "size": f"{len(lons)},{len(lats)}", "format": "tiff",
        "pixelType": "F32", "interpolation": "RSP_BilinearInterpolation", "f": "image",
    }, timeout=300).content
    elev = _tiff_floats(blob)
    elev[(elev < -500) | (elev > 9000)] = np.nan
    return elev


def elevation_m(lats, lons):
    """(rows, cols) ground elevation in m for cell centers lats (north to south) by lons; NaN offshore."""
    if CACHE.exists():
        c = np.load(CACHE)
        same = c["lats"].shape == lats.shape and c["lons"].shape == lons.shape
        if same and np.allclose(c["lats"], lats) and np.allclose(c["lons"], lons):
            return c["elev"]
    elev = _fetch(lats, lons)
    CACHE.parent.mkdir(exist_ok=True)
    np.savez_compressed(CACHE, lats=lats, lons=lons, elev=elev.astype(np.float32))
    return elev
