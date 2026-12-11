"""SNOWPACK (SLF's physical snowpack model) on the SNODAS / NOHRSC 30-arc-second grid (about 1 km), at every cell
above MIN_ELEV_FT, forced by HRRR hourly weather with temperature moved from HRRR's 3 km terrain to the cell's own
elevation. Each cell's modeled snowpack carries over between builds as its profile (.sno); a cell without one starts
from that day's SNODAS depth and SWE as uniform rounded grains, so its layering only reflects weather since then."""
import logging
import math
import os
import subprocess
import tempfile
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path

import numpy as np

log = logging.getLogger(__name__)
BIN = os.environ.get("SNOWPACK_BIN", "snowpack")
MIN_ELEV_FT = 1500
LAPSE_K_PER_M = 0.0065
CHUNK = 250
LAYER_M = 0.05
ICE_DENSITY = 917.0
START_DENSITY = 300.0
CM_PER_IN = 2.54
GRAIN = {1: "New snow", 2: "Decomposing new snow", 3: "Rounded grains", 4: "Facets", 5: "Depth hoar",
         6: "Surface hoar", 7: "Melt forms", 8: "Ice crust", 9: "Graupel"}
SURFACES = ("No snow", *GRAIN.values(), "Wet snow", "Melt-freeze crust", "Unknown")


@dataclass
class Cell:
    id: str
    lat: float
    lon: float
    elev_m: float
    j: int
    rc: tuple


INI = """[General]
BUFFER_SIZE = 370
BUFF_BEFORE = 1.5

[Input]
COORDSYS = UTM
COORDPARAM = 10T
TIME_ZONE = 0
METEO = SMET
METEOPATH = {dir}/in
METEOFILE1 = {sid}.smet
SNOW = SMET
SNOWPATH = {dir}/in
SNOWFILE1 = {sid}

[Output]
COORDSYS = UTM
COORDPARAM = 10T
TIME_ZONE = 0
METEOPATH = {dir}/out
SNOWPATH = {dir}/out
EXPERIMENT = res
TS_WRITE = true
TS_FORMAT = MET
TS_START = {out_at}
TS_DAYS_BETWEEN = 0.04166667
PROF_WRITE = true
PROF_FORMAT = PRO
AGGREG_PRF = false
PROF_START = {out_at}
PROF_DAYS_BETWEEN = 0.04166667
SNOW_WRITE = true

[Snowpack]
MEAS_TSS = false
ENFORCE_MEASURED_SNOW_HEIGHTS = false
SW_MODE = INCOMING
HEIGHT_OF_WIND_VALUE = 10.0
HEIGHT_OF_METEO_VALUES = 2.0
ATMOSPHERIC_STABILITY = MO_MICHLMAYR
ROUGHNESS_LENGTH = 0.002
CALCULATION_STEP_LENGTH = 15.0
CHANGE_BC = false
THRESH_CHANGE_BC = -1.0
SNP_SOIL = false
SOIL_FLUX = false
GEO_HEAT = 0.06
CANOPY = false

[SnowpackAdvanced]
SNOW_EROSION = NONE

[Generators]
TSG::generator1 = CST
TSG::arg1::value = 273.15

[Filters]
PSUM::filter1 = min
PSUM::arg1::soft = true
PSUM::arg1::min = 0.0
RH::filter1 = min_max
RH::arg1::soft = true
RH::arg1::min = 0.05
RH::arg1::max = 1.0
ISWR::filter1 = min_max
ISWR::arg1::soft = true
ISWR::arg1::min = 0
ISWR::arg1::max = 1500

[Interpolations1D]
MAX_GAP_SIZE = 21600
PSUM::resample1 = accumulate
PSUM::ARG1::period = 900
VW::resample1 = nearest
VW::ARG1::extrapolate = true
DW::resample1 = nearest
DW::ARG1::extrapolate = true
"""


def _stamp(t):
    return t.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M")


def _header(cell):
    return (f"SMET 1.1 ASCII\n[HEADER]\nstation_id = {cell.id}\nstation_name = {cell.id}\nlatitude = {cell.lat:.4f}\n"
            f"longitude = {cell.lon:.4f}\naltitude = {cell.elev_m:.1f}\nnodata = -999\ntz = 0\n")


def forcing(cell, series):
    """SMET text of the cell's hourly HRRR weather, temperature moved to the cell's elevation."""
    f, j = series.fields, series.col[cell.j]
    shift = (float(series.hgt_m[j]) - cell.elev_m) * LAPSE_K_PER_M
    rows = []
    for i, t in enumerate(series.times):
        u, v = float(f["u"][i, j]), float(f["v"][i, j])
        dw = (math.degrees(math.atan2(-u, -v)) + 360) % 360
        rows.append(f"{_stamp(t)} {f['ta_k'][i, j] + shift:.2f} {f['rh'][i, j] / 100:.3f} {math.hypot(u, v):.2f} {dw:.0f} "
                    f"{max(0, f['iswr'][i, j]):.1f} {f['ilwr'][i, j]:.1f} {max(0, f['psum'][i, j]):.3f}")
    return _header(cell) + "fields = timestamp TA RH VW DW ISWR ILWR PSUM\n[DATA]\n" + "\n".join(rows) + "\n"


def initial_profile(cell, start, depth_m, swe_mm):
    """SNO text: the snowpack at `start` as LAYER_M layers of rounded grains at the SNODAS bulk density."""
    density = min(max(swe_mm / depth_m if depth_m and swe_mm else START_DENSITY, 100.0), 550.0)
    n = int(depth_m // LAYER_M) if depth_m else 0
    ice = density / ICE_DENSITY
    layers = [f"{_stamp(start - timedelta(days=n - i))} {LAYER_M:.4f} 270.15 {ice:.4f} 0.0 {1 - ice:.4f} 0.0 0.0 "
              "0.0 0.0 0.5 0.25 0.0 1.0 0 0.0 1 0.0 0.0" for i in range(n)]
    return (_header(cell) + f"ProfileDate = {_stamp(start)}\nHS_Last = {n * LAYER_M:.4f}\nSlopeAngle = 0.0\n"
            f"SlopeAzi = 0.0\nnSoilLayerData = 0\nnSnowLayerData = {n}\nSoilAlbedo = 0.09\nBareSoil_z0 = 0.200\n"
            "CanopyHeight = 0.00\nCanopyLeafAreaIndex = 0.00\nCanopyDirectThroughfall = 1.00\nErosionLevel = 0\n"
            "TimeCountDeltaHS = 0.0\nfields = timestamp Layer_Thick T Vol_Frac_I Vol_Frac_W Vol_Frac_V Vol_Frac_S "
            "Rho_S Conduc_S HeatCapac_S rg rb dd sp mk mass_hoar ne CDot metamo\n[DATA]\n" + "\n".join(layers) + "\n")


def profile_date(sno):
    for line in sno.splitlines():
        if line.startswith("ProfileDate"):
            try:
                return datetime.fromisoformat(line.split("=", 1)[1].strip()).replace(tzinfo=timezone.utc)
            except ValueError:
                return None
    return None


def _met_last(path):
    """The last row of the time series output, by column name."""
    names, last = None, None
    for line in path.read_text(errors="replace").splitlines():
        if line.startswith("ID,"):
            names = [n.strip() for n in line.split(",")]
        elif names and line[:4].isdigit() and "," in line:
            last = line.split(",")
    return dict(zip(names, last)) if names and last else {}


def _pro_surface(path):
    """(grain type code, liquid water %) of the top snow layer in the last profile, or (None, None)."""
    grain = lwc = None
    for line in path.read_text(errors="replace").splitlines():
        code, _, rest = line.partition(",")
        if code == "0500":
            grain = lwc = None
        elif code in ("0513", "0506"):
            vals = rest.split(",")
            if not vals or not vals[0].strip().isdigit() or int(vals[0]) <= 0:
                continue
            values = [float(x) for x in vals[1:] if x.strip()]
            if not values:
                continue
            # The grain type line ends with one extra value after the top layer.
            top = values[-2] if code == "0513" and len(values) > 1 else values[-1]
            if code == "0513":
                grain = int(top)
            else:
                lwc = top
    return grain, lwc


def surface(grain, lwc):
    if grain is None:
        return "No snow"
    primary = grain // 100
    if primary == 7:
        return "Wet snow" if lwc else "Melt-freeze crust"
    return GRAIN.get(primary, "Unknown")


def _num(row, key):
    try:
        v = float(row.get(key, ""))
    except ValueError:
        return None
    return None if v <= -999 else v


def _run(cell, sno, series, end, work):
    """(profile at `end`, (depth in, new snow in 24h in, SWE in, surface index into SURFACES))."""
    work = Path(work)
    (work / "in").mkdir(parents=True, exist_ok=True)
    (work / "out").mkdir(exist_ok=True)
    (work / "in" / f"{cell.id}.smet").write_text(forcing(cell, series))
    (work / "in" / f"{cell.id}.sno").write_text(sno)
    # Output starts at the last hour only: SNOWPACK counts TS_START / PROF_START in days from the profile's date.
    out_at = max(0.0, (end - profile_date(sno)).total_seconds() / 86400 - 1 / 48)
    (work / "io.ini").write_text(INI.format(dir=work, sid=cell.id, out_at=f"{out_at:.6f}"))
    proc = subprocess.run([BIN, "-c", str(work / "io.ini"), "-e", _stamp(end)], cwd=work,
                          capture_output=True, text=True, timeout=300)
    out_sno = work / "out" / f"{cell.id}_res.sno"
    if proc.returncode or not out_sno.exists():
        raise RuntimeError(f"SNOWPACK {cell.id}: {(proc.stderr or proc.stdout)[-400:]}")
    row = _met_last(work / "out" / f"{cell.id}_res.met")
    depth, hn24, swe = (_num(row, "Modelled snow depth (vertical)"), _num(row, "Height of new snow HN (24h vertical)"),
                        _num(row, "SWE (of snowpack)"))
    inches = lambda v, k=CM_PER_IN: None if v is None else round(max(v, 0) / k, 1)
    kind = surface(*_pro_surface(work / "out" / f"{cell.id}_res.pro")) if depth else "No snow"
    return out_sno.read_text(), (inches(depth), inches(hn24), inches(swe, 25.4), SURFACES.index(kind))


def point(cell, sno, history, ahead, ahead_end, last_now=None):
    """(profile to keep for the next build, now, +48h) for one cell; +48h is None without forecast hours. With no
    HRRR hour newer than the profile, the profile and `last_now` stand."""
    with tempfile.TemporaryDirectory() as tmp:
        start = profile_date(sno)
        past = history.after(start - timedelta(hours=2))
        if past.times and past.times[-1] > start:
            end = past.times[-1]
            kept, now = _run(cell, sno, past, end, Path(tmp) / "now")
        elif last_now is not None:
            end, kept, now = start, sno, last_now
        else:
            raise RuntimeError(f"SNOWPACK {cell.id}: no HRRR hours after {start}")
        later = history.after(end - timedelta(hours=2)).join(ahead.after(end))
        ahead_out = None
        if later.times and later.times[-1] > end:
            _, ahead_out = _run(cell, kept, later, min(ahead_end, later.times[-1]), Path(tmp) / "ahead")
    return kept, now, ahead_out


def needs_start(state, first):
    """Whether a saved state can't continue: no profile, an unreadable date, or older than the HRRR history."""
    sno = (state or {}).get("sno")
    saved_at = profile_date(sno) if sno else None
    return not saved_at or saved_at < first


_shared = {}


def _init(history, ahead, ahead_end):
    _shared.update(history=history, ahead=ahead, ahead_end=ahead_end)


def _chunk(jobs):
    """[(cell id, state or None, (now, +48h) or error)] for (cell, state, start depth) jobs, in a worker process."""
    history, ahead, ahead_end = _shared["history"], _shared["ahead"], _shared["ahead_end"]
    first = history.times[0]
    out = []
    for cell, state, start_depth in jobs:
        state = state or {}
        sno, since, last_now = state.get("sno"), state.get("since"), state.get("now")
        try:
            if needs_start(state, first):
                begin = first + timedelta(hours=1)
                sno, since, last_now = initial_profile(cell, begin, *start_depth), begin.isoformat(), None
            kept, now, later = point(cell, sno, history, ahead, ahead_end, last_now)
            out.append((cell.id, {"sno": kept, "since": since, "now": now}, (now, later)))
        except Exception as e:
            out.append((cell.id, None, str(e)))
    return out


def run_grid(cells, previous, history, ahead, ahead_end, start_depths, workers=os.cpu_count() or 4):
    """({cell id: {"sno": profile, "since": model start, "now": values}}, {cell id: (now, +48h)}, failed cell ids).
    `previous` is the last build's states; a cell whose profile is missing or older than the HRRR history starts
    from start_depths[cell id] = (depth m, SWE mm)."""
    states, results, failed = {}, {}, []
    jobs = [(c, previous.get(c.id), start_depths.get(c.id, (0.0, 0.0))) for c in cells]
    chunks = [jobs[i:i + CHUNK] for i in range(0, len(jobs), CHUNK)]
    with ProcessPoolExecutor(workers, initializer=_init, initargs=(history, ahead, ahead_end)) as pool:
        for done in pool.map(_chunk, chunks):
            for cid, state, result in done:
                if state is None:
                    log.info("%s", result)
                    failed.append(cid)
                else:
                    states[cid], results[cid] = state, result
    return states, results, failed
