
import math
import Rhino.Geometry as rg

_BLEND_CONTINUITY = [
    rg.BlendContinuity.Position,
    rg.BlendContinuity.Tangency,
    rg.BlendContinuity.Curvature,
]


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _offset_curve(curve, distance, tolerance):
    """Offset a curve in World XY with sharp corners and return a single curve."""
    result = curve.Offset(
        rg.Plane.WorldXY, distance, tolerance, rg.CurveOffsetCornerStyle.Sharp
    )
    if not result:
        raise ValueError("Could not offset curve by {}.".format(distance))
    if len(result) > 1:
        result = rg.Curve.JoinCurves(result, tolerance)
    return result[0]


def _blend(curve_a, curve_b, continuity):
    """Blend from the end of curve_a to the start of curve_b (bulge 1, 1)."""
    index = max(0, min(2, int(continuity)))
    return rg.Curve.CreateBlendCurve(curve_a, curve_b, _BLEND_CONTINUITY[index], 1.0, 1.0)


def _flipped(curve):
    copy = curve.DuplicateCurve()
    copy.Reverse()
    return copy


def _loft(curve_a, curve_b, loft_type=rg.LoftType.Normal):
    breps = rg.Brep.CreateFromLoft(
        [curve_a, curve_b], rg.Point3d.Unset, rg.Point3d.Unset, loft_type, False
    )
    if not breps:
        raise ValueError("Loft failed.")
    return breps[0]


def _cap(curves, tolerance):
    """Join curves into a closed loop and fill it (planar if possible, else a patch)."""
    joined = rg.Curve.JoinCurves(curves, tolerance)
    if not joined:
        raise ValueError("Could not join cap curves.")
    loop = joined[0]
    planar = rg.Brep.CreatePlanarBreps(loop, tolerance)
    if planar:
        return planar[0]
    patch = rg.Brep.CreatePatch([loop], 10, 10, tolerance)
    if patch is None:
        raise ValueError("Could not fill cap curve.")
    return patch


def _ridge_brep(curve, heights, offset_left, offset_right, count, crest_width,
                continuity, tolerance):
    """
    Shared builder for the two curve functions.

    curve        : Rhino.Geometry.Curve -- pouring path (in World XY)
    heights      : list of float -- height per pour point (last value repeats)
    offset_left  : float -- base offset distance on the positive side
    offset_right : float -- base offset distance on the negative side
    """
    if curve is None:
        raise ValueError("curve must be provided.")
    if not heights:
        raise ValueError("At least one height must be given.")

    # Divide the curve into pour points and lift each one to its cone tip.
    params = curve.DivideByCount(int(count), True)
    tips = []
    for i, t in enumerate(params):
        point = curve.PointAt(t)
        h = heights[min(i, len(heights) - 1)]
        tips.append(rg.Point3d(point.X, point.Y, point.Z + h))

    # Crest: a curve through the tips, widened slightly so it can be capped.
    crest = rg.Curve.CreateInterpolatedCurve(tips, 3, rg.CurveKnotStyle.Chord)
    top_a = _offset_curve(crest, crest_width, tolerance)
    top_b = _offset_curve(crest, -crest_width, tolerance)

    # Base: the pouring curve offset to both sides.
    base_a = _offset_curve(curve, offset_left, tolerance)
    base_b = _offset_curve(curve, -offset_right, tolerance)

    # Rounded ends: blend the two sides together at the end and the start.
    base_end = _blend(base_a, _flipped(base_b), continuity)
    base_start = _blend(_flipped(base_a), base_b, continuity)
    top_end = _blend(top_a, _flipped(top_b), continuity)
    top_start = _blend(_flipped(top_a), top_b, continuity)

    parts = [
        _loft(base_a, top_a),                                  # side A
        _loft(base_b, top_b),                                  # side B
        _loft(base_end, top_end, rg.LoftType.Straight),        # end face
        _loft(base_start, top_start, rg.LoftType.Straight),    # start face
        _cap([base_end, base_start, base_a, base_b], tolerance),  # bottom
        _cap([top_end, top_start, top_a, top_b], tolerance),      # crest
    ]
    return list(rg.Brep.JoinBreps(parts, tolerance))


# ---------------------------------------------------------------------------
# 1. ridge along a curve
# ---------------------------------------------------------------------------


def sand_ridge_along_curve(
    curve,
    radius=19.0,
    height=25.0,
    count=10,
    crest_width=0.1,
    continuity=1,
    tolerance=0.001,
):
    """
    Build a sand ridge poured along a curve.

    curve       : Rhino.Geometry.Curve -- pouring path, lying in World XY
    radius      : float -- base half-width (offset to each side of the curve)
    height      : float -- height of the ridge above the curve
    count       : int   -- number of segments the curve is divided into
    crest_width : float -- half-width of the flat crest along the top
    continuity  : int   -- end blend continuity: 0 position, 1 tangency, 2 curvature
    tolerance   : float -- model tolerance for offsets and joins

    Returns a list of Rhino.Geometry.Brep (one closed Brep when the join succeeds).
    """
    return _ridge_brep(
        curve, [height], radius, radius, count, crest_width, continuity, tolerance
    )


# ---------------------------------------------------------------------------
# 2. ridge along a curve with varying widths / heights
# ---------------------------------------------------------------------------


def sand_ridge_along_curve_variable(
    curve,
    radii=None,
    heights=None,
    count=10,
    crest_width=0.1,
    continuity=1,
    tolerance=0.001,
):
    """
    Build several sand ridges along the same curve, one per (radius, height) pair.

    Each radius is used for both the left and the right side of its ridge, so
    radii [27, 18] with heights [22, 15] give a wide, tall ridge (r 27, h 22)
    and a narrower, lower one (r 18, h 15) poured along the same path.

    curve       : Rhino.Geometry.Curve -- pouring path, lying in World XY
    radii       : list of float -- base half-width of each ridge. Default [27, 18].
    heights     : list of float -- height of each ridge. Default [22, 15].
                  If radii and heights have different lengths, the last value of
                  the shorter list is repeated (Grasshopper "longest list").
    count       : int   -- number of segments the curve is divided into
    crest_width : float -- half-width of the crest along the top
    continuity  : int   -- end blend continuity: 0 position, 1 tangency, 2 curvature
    tolerance   : float -- model tolerance for offsets and joins

    Returns a list of Rhino.Geometry.Brep, one ridge per pair.
    """
    if radii is None:
        radii = [27.0, 18.0]
    if heights is None:
        heights = [22.0, 15.0]
    if not isinstance(radii, (list, tuple)):
        radii = [radii]
    if not isinstance(heights, (list, tuple)):
        heights = [heights]
    if not radii or not heights:
        raise ValueError("radii and heights must not be empty.")

    ridges = []
    for i in range(max(len(radii), len(heights))):
        radius = float(radii[min(i, len(radii) - 1)])
        height = float(heights[min(i, len(heights) - 1)])
        ridges.extend(
            _ridge_brep(
                curve, [height], radius, radius, count, crest_width, continuity,
                tolerance,
            )
        )
    return ridges


# ---------------------------------------------------------------------------
# 3. cones at points
# ---------------------------------------------------------------------------


def sand_cones_at_points(points, volumes, slope_angle=34.0, tolerance=0.001):
    """
    Pour a sand cone of a given volume at each point and union overlapping cones.

    points      : list of Rhino.Geometry.Point3d -- cone locations (Z is ignored,
                  every cone base sits on World XY at Z = 0)
    volumes     : list of float -- positive cone volume per point (model units cubed)
    slope_angle : float -- angle of repose of the sand, in degrees above horizontal
    tolerance   : float -- tolerance for the boolean union

    Returns a tuple (cones, breps, status):
        cones  : list of Rhino.Geometry.Brep -- individual capped cones
        breps  : list of Rhino.Geometry.Brep -- unioned result (the cones if the
                 union fails)
        status : str -- description of the union result
    """
    points = list(points or [])
    volumes = list(volumes or [])
    if len(points) != len(volumes):
        raise ValueError("points and volumes must have the same number of items.")

    slope = math.tan(math.radians(slope_angle))
    down = rg.Vector3d(0.0, 0.0, -1.0)

    cones = []
    for index, (point, volume) in enumerate(zip(points, volumes)):
        volume = float(volume)
        if not math.isfinite(volume) or volume <= 0.0:
            raise ValueError(
                "Volume at index {} must be positive and finite.".format(index)
            )

        # V = pi * r^2 * h / 3 with r = h / tan(slope)  ->  solve for h
        height = (3.0 * volume * slope * slope / math.pi) ** (1.0 / 3.0)
        radius = height / slope
        apex = rg.Point3d(point.X, point.Y, height)
        cone = rg.Cone(rg.Plane(apex, down), height, radius)
        if not cone.IsValid:
            raise ValueError("Could not create a valid cone for point {}.".format(index))
        cones.append(cone.ToBrep(True))

    union = rg.Brep.CreateBooleanUnion(cones, tolerance) if cones else None
    breps = [b for b in union if b is not None] if union else []

    if breps:
        status = "Solid union succeeded: {} Brep(s) from {} cone(s).".format(
            len(breps), len(cones)
        )
    elif cones:
        breps = cones
        status = "Warning: solid union failed; returning the {} cone(s).".format(
            len(cones)
        )
    else:
        status = "No cones to union."

    return cones, breps, status

'______________________________________________________________________________________________________________________________________________'



'From Here on this script just serves as a summary of the components. It does not work by itself. You can Find the components in the CDF_Cymatica_Grasshopper-File. Link up the panel to the Root containing the cdf-folder!!!'

"""CDF cymatics study: original NumPy implementation of a modal plate model.

Rhino-independent numerical core. Coordinates are in the unit square.
This is a visual sand-transport model, not a granular mechanics solver.
See README.md for sources, differences from Cymatica, and validation limits.
"""
import json
import math
import numpy as np

VERSION = 1


def _bounded(value, low, high, name):
    value = float(value)
    if not math.isfinite(value) or not low <= value <= high:
        raise ValueError("{} must be between {} and {}".format(name, low, high))
    return value


def configuration(hz=528.0, size=400.0, ratio=1.0, mix=0.0,
                  damping=0.01, plate_c=5.5, resolution=161,
                  band_fraction=0.13):
    """JSON keeps the interface between GH components explicit and portable."""
    cfg = dict(version=VERSION,
               hz=_bounded(hz, 20, 2600, "Hz"),
               size=_bounded(size, 0.001, 1e7, "Size"),
               ratio=_bounded(ratio, 0.125, 4, "Ratio"),
               mix=_bounded(mix, 0, 1, "Mix"),
               damping=_bounded(damping, 0.001, 0.2, "Damping"),
               plate_c=_bounded(plate_c, 1, 100, "PlateC"),
               resolution=int(_bounded(resolution, 81, 321, "Resolution")),
               band_fraction=_bounded(band_fraction, 0.01, 0.4, "Band"))
    if cfg["mix"] > 0 and not 20 <= cfg["hz"] * cfg["ratio"] <= 4096:
        raise ValueError("The second tone Hz * Ratio must be 20 to 4096 Hz.")
    # A field sample grid should resolve the shortest admitted wavelengths.
    max_n = int(math.sqrt(4480.0 / cfg["plate_c"]))
    cfg["resolution"] = max(cfg["resolution"], 6 * max_n + 1)
    return json.dumps(cfg, sort_keys=True, separators=(",", ":"))


def read_configuration(model):
    cfg = json.loads(str(model))
    if cfg.get("version") != VERSION:
        raise ValueError("Incompatible Model. Use component 01 from this package.")
    return cfg


def modal_response(frequency, plate_c=5.5, damping=0.01, slots=4):
    """Centre-driven, symmetric Waller modes; coherent complex response.

    phi = cos(n*pi*x)*cos(m*pi*y) + cos(m*pi*x)*cos(n*pi*y)
    f_nm = C*(n*n + m*m)
    G_nm = phi(centre)/mass / (f_nm^2 - f^2 + i*eta*f_nm*f)

    Select complete equal-frequency groups, up to four modes. The complex
    response retains phase/sign; adding only positive magnitudes is incorrect.
    """
    frequency = _bounded(frequency, 1, 4096, "frequency")
    plate_c = _bounded(plate_c, 1, 100, "plate_c")
    damping = _bounded(damping, 0.001, 0.2, "damping")
    groups = {}
    for n in range(2, int(math.sqrt(4480.0 / plate_c)) + 1, 2):
        for m in range(0, n + 1, 2):
            eigenvalue = n * n + m * m
            natural_hz = plate_c * eigenvalue
            if natural_hz > 4480.0:
                break
            mass = 1.0 if m == 0 or m == n else 0.5
            excitation = 2.0 * (-1.0) ** ((n + m) // 2)
            response = (excitation / mass) / complex(
                natural_hz ** 2 - frequency ** 2,
                damping * natural_hz * frequency)
            groups.setdefault(eigenvalue, []).append(
                dict(n=n, m=m, natural_hz=natural_hz, response=response))
    ordered = sorted(groups.values(), key=lambda g: (
        -max(abs(v["response"]) for v in g), g[0]["natural_hz"]))
    selected = []
    for group in ordered:
        if selected and len(selected) + len(group) > slots:
            break
        selected.extend(sorted(group, key=lambda v: (-abs(v["response"]), v["n"])))
        if len(selected) >= slots:
            break
    normalizer = math.sqrt(sum(abs(v["response"]) ** 2 for v in selected))
    strongest = max(abs(v["response"]) for v in selected)
    for mode in selected:
        mode["relative_weight"] = abs(mode["response"]) / strongest
        mode["coefficient"] = mode.pop("response") / normalizer
    return selected


def evaluate_tone(x, y, modes):
    """Return squared amplitude and its two analytic derivatives."""
    shape = np.broadcast(x, y).shape
    displacement = np.zeros(shape, dtype=np.complex128)
    dx = np.zeros_like(displacement)
    dy = np.zeros_like(displacement)
    for mode in modes:
        a, b = mode["n"] * np.pi, mode["m"] * np.pi
        cx, sx = np.cos(a * x), np.sin(a * x)
        cy, sy = np.cos(a * y), np.sin(a * y)
        bx, tx = np.cos(b * x), np.sin(b * x)
        by, ty = np.cos(b * y), np.sin(b * y)
        coefficient = mode["coefficient"]
        displacement += coefficient * (cx * by + bx * cy)
        dx += coefficient * (-a * sx * by - b * tx * cy)
        dy += coefficient * (-b * cx * ty - a * bx * sy)
    conjugate = displacement.conjugate()
    return (np.abs(displacement) ** 2,
            2 * np.real(conjugate * dx), 2 * np.real(conjugate * dy))


class PlateField:
    """Cache vibration energy/gradient once per change, then interpolate."""
    def __init__(self, model):
        self.model = str(model)
        self.config = read_configuration(model)
        c = self.config
        self.tones = [(c["hz"], 1.0)]
        if c["mix"] > 0 and abs(c["ratio"] - 1.0) > 1e-10:
            self.tones.append((c["hz"] * c["ratio"], c["mix"]))
        self.responses = [modal_response(f, c["plate_c"], c["damping"])
                          for f, amplitude in self.tones]
        self.resolution = c["resolution"]
        axis = np.linspace(0.0, 1.0, self.resolution)
        x, y = np.meshgrid(axis, axis)
        self.grid = np.zeros((3, self.resolution, self.resolution))
        power = sum(a * a for f, a in self.tones)
        for (frequency, amplitude), response in zip(self.tones, self.responses):
            self.grid += (amplitude ** 2 / power) * np.stack(evaluate_tone(x, y, response))
        self.band = float(np.quantile(np.sqrt(self.grid[0]), c["band_fraction"]))
        self.band = max(self.band, 1e-6)
        self.max_mode = max(m["n"] for r in self.responses for m in r)

    def sample(self, positions):
        """Bilinear samples; rows are particles, columns are x,y in [0,1]."""
        uv = np.clip(positions, 0.0, 1.0) * (self.resolution - 1)
        ij = np.minimum(uv.astype(np.intp), self.resolution - 2)
        x, y = ij[:, 0], ij[:, 1]
        ax, ay = (uv - ij).T
        g = self.grid
        return ((1 - ax) * (1 - ay) * g[:, y, x]
                + ax * (1 - ay) * g[:, y, x + 1]
                + (1 - ax) * ay * g[:, y + 1, x]
                + ax * ay * g[:, y + 1, x + 1]).T

    def describe(self):
        rows = []
        for (frequency, amplitude), modes in zip(self.tones, self.responses):
            rows.append("{:.2f} Hz, relative tone amplitude {:.2f}: {}".format(
                frequency, amplitude, "; ".join(
                    "({n},{m}) {natural_hz:.1f} Hz [{weight:.0%}]".format(
                        weight=m["relative_weight"], **m) for m in modes)))
        rows.append("Grid {} x {}; resting band {:.4f}".format(
            self.resolution, self.resolution, self.band))
        return "\n".join(rows)


class SandState:
    """Persistent point transport with relaxation, agitation and resting bands.

    Original approximation: bilinear lookup, continuous damping, seeded noise.
    No collision detection, bounce height, stacking, or calibrated time scale.
    """
    def __init__(self, count=5000, seed=1):
        self.count = int(_bounded(count, 1, 100000, "Count"))
        self.seed = int(_bounded(seed, 0, 4294967295, "Seed"))
        self.rng = np.random.default_rng(self.seed)
        self.positions = self.rng.random((self.count, 2))
        self.velocity = np.zeros_like(self.positions)
        self.rest_fraction = self.rng.uniform(0.2, 1.0, self.count)
        self.frame = 0
        self.time = 0.0

    def advance(self, field, dt=1.0 / 120.0, substeps=4,
                activity=1.0, speed=0.20, jitter=0.6):
        dt = _bounded(dt, 0.0001, 1.0 / 30.0, "dt")
        substeps = int(_bounded(substeps, 1, 24, "Substeps"))
        activity = _bounded(activity, 0, 2, "Activity")
        speed = _bounded(speed, 0, 1, "Speed")
        jitter = _bounded(jitter, 0, 3, "Jitter")
        if activity == 0:
            self.velocity.fill(0.0)
        else:
            # Each grain stops at its own level within a low-amplitude band.
            threshold = field.band * self.rest_fraction
            relaxation = -math.expm1(-18.0 * dt)
            max_step = 0.20 / max(1, field.max_mode)
            for _ in range(substeps):
                sampled = field.sample(self.positions)
                amplitude = np.sqrt(np.maximum(sampled[:, 0], 0.0))
                gradient = sampled[:, 1:]
                moving = amplitude > threshold
                norm = np.sqrt(np.sum(gradient * gradient, axis=1) + 9.0)
                target = -speed * activity * gradient / norm[:, None]
                self.velocity += relaxation * (target - self.velocity)
                self.velocity += (jitter * activity * math.sqrt(dt)
                                  * amplitude[:, None]
                                  * self.rng.standard_normal((self.count, 2)))
                self.velocity[~moving] = 0.0
                step = dt * self.velocity
                length = np.linalg.norm(step, axis=1)
                step *= np.minimum(1.0, max_step / np.maximum(length, 1e-12))[:, None]
                self.positions += step
                # Reflect independently in x/y. The step cap is smaller than 1.
                outside = (self.positions < 0.0) | (self.positions > 1.0)
                self.velocity[outside] *= -1.0
                self.positions = np.where(self.positions < 0, -self.positions, self.positions)
                self.positions = np.where(self.positions > 1, 2 - self.positions, self.positions)
                np.clip(self.positions, 0.0, 1.0, out=self.positions)
        self.time += dt * substeps
        self.frame += 1


def density_grid(positions, resolution=49, smoothing=3):
    """Smoothed counts, normalized to peak 1. This is NOT physical pile height."""
    resolution = int(_bounded(resolution, 9, 161, "Snapshot resolution"))
    smoothing = int(_bounded(smoothing, 0, 20, "Smoothing"))
    q = np.clip(np.asarray(positions, dtype=float), 0.0, 1.0)
    histogram, _, _ = np.histogram2d(q[:, 1], q[:, 0], bins=resolution,
                                    range=((0, 1), (0, 1)))
    kernel = np.array([1, 4, 6, 4, 1], dtype=float) / 16.0
    for _ in range(smoothing):
        for axis in (0, 1):
            pad = [(0, 0), (0, 0)]
            pad[axis] = (2, 2)
            padded = np.pad(histogram, pad, mode="reflect")
            histogram = np.apply_along_axis(
                lambda row: np.convolve(row, kernel, mode="valid"), axis, padded)
    return histogram / max(float(histogram.max()), 1e-12)


def rhino_cloud(positions, size):
    """Rhino import stays at the display boundary; numerical core is portable."""
    import Rhino.Geometry as rg
    from System.Collections.Generic import List
    points = List[rg.Point3d]()
    for x, y in positions:
        points.Add(rg.Point3d(float(x) * size, float(y) * size, 0.0))
    return rg.PointCloud(points)


def rhino_density_surface(positions, size, resolution=49, height=8.0):
    """Cubic control-point surface: nonnegative smoothed illustrative relief."""
    import Rhino.Geometry as rg
    from System.Collections.Generic import List
    height = _bounded(height, 0, size, "Height")
    density = density_grid(positions, resolution)
    count = density.shape[0]
    points = List[rg.Point3d]()
    # Rhino's rectangular control-point array: v varies fastest.
    for u in range(count):
        for v in range(count):
            points.Add(rg.Point3d(size * u / (count - 1), size * v / (count - 1),
                                  height * float(density[v, u])))
    surface = rg.NurbsSurface.CreateFromPoints(points, count, count, 3, 3)
    if surface is None or not surface.IsValid:
        raise RuntimeError("Rhino could not construct the density surface.")
    return surface

'______________________________________________________________________________________________________________________________________________'

'From Here on this script just serves as a summary of the components. It does not work by itself. You can Find the components in the CDF_Dune_Grasshopper-File. Link up the panel to the Root containing the cdf-folder!!!'


import json
import math
import numpy as np

VERSION = 2


def _bounded(value, low, high, name):
    value = float(value)
    if not math.isfinite(value) or not low <= value <= high:
        raise ValueError("{} must be between {} and {}".format(name, low, high))
    return value


def configuration(hz=528.0, size=400.0, damping=0.01,
                  plate_c=5.5, band_fraction=0.13):
    """Create the shared GH configuration as portable JSON."""
    cfg = dict(
        version=VERSION,
        hz=_bounded(hz, 20.0, 2600.0, "Hz"),
        size=_bounded(size, 0.001, 1e7, "Size"),
        damping=_bounded(damping, 0.001, 0.2, "Damping"),
        plate_c=_bounded(plate_c, 1.0, 100.0, "PlateC"),
        band_fraction=_bounded(band_fraction, 0.01, 0.4, "Band")
    )
    return json.dumps(cfg, sort_keys=True, separators=(",", ":"))


def read_configuration(model):
    cfg = json.loads(str(model))
    if cfg.get("version") != VERSION:
        raise ValueError(
            "Incompatible Model. Replace cymatics.py and Plate_Field.py together."
        )
    return cfg


def modal_response(frequency, plate_c=5.5, damping=0.01, slots=4):
    """Centre-driven symmetric Waller modes with coherent complex response."""
    frequency = _bounded(frequency, 1.0, 4096.0, "frequency")
    plate_c = _bounded(plate_c, 1.0, 100.0, "plate_c")
    damping = _bounded(damping, 0.001, 0.2, "damping")

    groups = {}
    max_n = int(math.sqrt(4480.0 / plate_c))

    for n in range(2, max_n + 1, 2):
        for m in range(0, n + 1, 2):
            eigenvalue = n * n + m * m
            natural_hz = plate_c * eigenvalue
            if natural_hz > 4480.0:
                break

            mass = 1.0 if m == 0 or m == n else 0.5
            excitation = 2.0 * (-1.0) ** ((n + m) // 2)
            response = (excitation / mass) / complex(
                natural_hz ** 2 - frequency ** 2,
                damping * natural_hz * frequency
            )
            groups.setdefault(eigenvalue, []).append(dict(
                n=n, m=m, natural_hz=natural_hz, response=response
            ))

    ordered = sorted(
        groups.values(),
        key=lambda g: (-max(abs(v["response"]) for v in g),
                       g[0]["natural_hz"])
    )

    selected = []
    for group in ordered:
        if selected and len(selected) + len(group) > slots:
            break
        selected.extend(sorted(
            group, key=lambda v: (-abs(v["response"]), v["n"])
        ))
        if len(selected) >= slots:
            break

    if not selected:
        raise RuntimeError("No vibration modes were found.")

    normalizer = math.sqrt(sum(abs(v["response"]) ** 2 for v in selected))
    strongest = max(abs(v["response"]) for v in selected)

    for mode in selected:
        mode["relative_weight"] = abs(mode["response"]) / strongest
        mode["coefficient"] = mode.pop("response") / normalizer

    return selected


def evaluate_tone(x, y, modes):
    """Return squared vibration amplitude and its analytic derivatives."""
    shape = np.broadcast(x, y).shape
    displacement = np.zeros(shape, dtype=np.complex128)
    dx = np.zeros_like(displacement)
    dy = np.zeros_like(displacement)

    for mode in modes:
        a = mode["n"] * np.pi
        b = mode["m"] * np.pi

        cx, sx = np.cos(a * x), np.sin(a * x)
        cy, sy = np.cos(a * y), np.sin(a * y)
        bx, tx = np.cos(b * x), np.sin(b * x)
        by, ty = np.cos(b * y), np.sin(b * y)

        coefficient = mode["coefficient"]
        displacement += coefficient * (cx * by + bx * cy)
        dx += coefficient * (-a * sx * by - b * tx * cy)
        dy += coefficient * (-b * cx * ty - a * bx * sy)

    return (
        np.abs(displacement) ** 2,
        2.0 * np.real(displacement.conjugate() * dx),
        2.0 * np.real(displacement.conjugate() * dy)
    )


class PlateField(object):
    """Cached single-frequency vibration field on a regular unit-square grid."""

    def __init__(self, model):
        self.model = str(model)
        self.config = read_configuration(model)
        c = self.config

        self.tones = [(c["hz"], 1.0)]
        self.responses = [
            modal_response(c["hz"], c["plate_c"], c["damping"])
        ]

        max_n = max(m["n"] for m in self.responses[0])
        self.resolution = max(81, 6 * max_n + 1)
        self.resolution = min(321, self.resolution)

        axis = np.linspace(0.0, 1.0, self.resolution)
        x, y = np.meshgrid(axis, axis)
        self.grid = np.stack(evaluate_tone(x, y, self.responses[0]))

        amplitude = np.sqrt(np.maximum(self.grid[0], 0.0))
        self.band = max(
            float(np.quantile(amplitude, c["band_fraction"])),
            1e-8
        )
        self.max_mode = max_n

    def sample(self, positions):
        """Bilinear samples; positions are N x 2 arrays in unit coordinates."""
        q = np.clip(np.asarray(positions, dtype=float), 0.0, 1.0)
        uv = q * (self.resolution - 1)
        ij = np.minimum(uv.astype(np.intp), self.resolution - 2)
        ix, iy = ij[:, 0], ij[:, 1]
        ax, ay = (uv - ij).T
        g = self.grid

        return (
            (1 - ax) * (1 - ay) * g[:, iy, ix]
            + ax * (1 - ay) * g[:, iy, ix + 1]
            + (1 - ax) * ay * g[:, iy + 1, ix]
            + ax * ay * g[:, iy + 1, ix + 1]
        ).T

    def describe(self):
        rows = []
        for m in self.responses[0]:
            rows.append(
                "Mode ({},{}) {:.1f} Hz [weight {:.0%}]".format(
                    m["n"], m["m"], m["natural_hz"], m["relative_weight"]
                )
            )
        rows.append(
            "Field grid {} x {}; resting band {:.5f}".format(
                self.resolution, self.resolution, self.band
            )
        )
        return "\n".join(rows)


def _smooth_grid(grid, passes=3):
    kernel = np.array([1, 4, 6, 4, 1], dtype=float) / 16.0
    result = np.asarray(grid, dtype=float).copy()

    for _ in range(int(passes)):
        for axis in (0, 1):
            pad = [(0, 0), (0, 0)]
            pad[axis] = (2, 2)
            padded = np.pad(result, pad, mode="reflect")
            result = np.apply_along_axis(
                lambda row: np.convolve(row, kernel, mode="valid"),
                axis, padded
            )
    return result


def relief_height_grid(field, resolution=81, height=12.0,
                       sand_amount=100.0, slope=40.0):
    """Build a smoothed nodal-ridge height grid with an approximate slope cap.

    SandAmount is a percentage (0..100) of the requested Height.
    Slope is the target maximum local incline in degrees (35..45).
    """
    resolution = int(_bounded(resolution, 9, 161, "Resolution"))
    height = _bounded(height, 0.0, field.config["size"], "Height")
    sand_amount = _bounded(sand_amount, 0.0, 100.0, "SandAmount")
    slope = _bounded(slope, 35.0, 45.0, "Slope")

    size = field.config["size"]
    axis = np.linspace(0.0, 1.0, resolution)
    x, y = np.meshgrid(axis, axis)
    positions = np.column_stack((x.ravel(), y.ravel()))

    sampled = field.sample(positions)
    amplitude = np.sqrt(np.maximum(sampled[:, 0], 0.0)).reshape(
        (resolution, resolution)
    )

    # Low vibration amplitude is interpreted as sand accumulation.
    band = max(float(field.band), 1e-8)
    relief = np.clip((band - amplitude) / band, 0.0, 1.0)
    relief = _smooth_grid(relief, passes=3)

    peak = float(relief.max())
    if peak > 1e-12:
        relief /= peak

    # SandAmount controls available material / resulting relief height.
    actual_height = height * (sand_amount / 100.0)
    z = relief * actual_height

    # Iterative local slope limiting. This is an approximation on the grid;
    # the final NURBS interpolation can vary slightly from this limit.
    max_gradient = math.tan(math.radians(slope))
    cell_size = size / float(resolution - 1)
    max_step = max_gradient * cell_size

    for _ in range(30):
        for axis_index in (0, 1):
            if axis_index == 0:
                a, b = z[:-1, :], z[1:, :]
            else:
                a, b = z[:, :-1], z[:, 1:]

            difference = b - a
            excess = np.maximum(np.abs(difference) - max_step, 0.0)
            correction = np.sign(difference) * excess * 0.5
            a += correction
            b -= correction

        np.maximum(z, 0.0, out=z)

    return z


def rhino_relief_surface(height_grid, size):
    """Create a Rhino NURBS surface from a square height grid."""
    import Rhino.Geometry as rg
    from System.Collections.Generic import List

    grid = np.asarray(height_grid, dtype=float)
    if grid.ndim != 2 or grid.shape[0] != grid.shape[1]:
        raise ValueError("Height grid must be square.")

    count = grid.shape[0]
    points = List[rg.Point3d]()

    # V varies fastest, matching Rhino's rectangular point-array convention.
    for u in range(count):
        for v in range(count):
            px = size * u / float(count - 1)
            py = size * v / float(count - 1)
            pz = float(grid[v, u])
            points.Add(rg.Point3d(px, py, pz))

    surface = rg.NurbsSurface.CreateFromPoints(
        points, count, count, 3, 3
    )
    if surface is None or not surface.IsValid:
        raise RuntimeError("Rhino could not construct a valid relief surface.")
    return surface

'______________________________________________________________________________________________________________________________________________'



'From Here on this script just serves as a summary of the components. It does not work by itself. You can Find the components in the CDF_Granular_Particles-File. Link up the panel to the Root containing the cdf-folder!!!'



"""CDF: colliding 3-D grains, CPU NumPy + Numba, millimetres and seconds.

Position correction + contact impulses/friction; this is a visual granular model,
not a calibrated DEM solver. No angular degrees of freedom or grain fracture.
Rhino imports are confined to the optional geometry adapters at the end.
"""
import json
import math
import time
import numpy as np
from numba import njit

VERSION = "1.0.0"


def bounded(value, low, high, name):
    value = float(value)
    if not math.isfinite(value) or not low <= value <= high:
        raise ValueError("{} must be between {} and {}.".format(name, low, high))
    return value


def configuration(count=600, diameter=3.0, variation=0.12, size=100.0,
                  source_radius=15.0, drop_height=10.0, walls=True, seed=1):
    d = bounded(diameter, 0.1, 100, "Diameter")
    size = bounded(size, 3 * d * (1 + float(variation)), 10000, "Size")
    cfg = dict(version=VERSION, count=int(bounded(count, 1, 20000, "Count")),
               diameter=d, variation=bounded(variation, 0, 0.35, "Variation"),
               size=size, source_radius=bounded(source_radius, 0, size / 2, "SourceRadius"),
               drop_height=bounded(drop_height, 0, 5000, "DropHeight"),
               walls=bool(walls), seed=int(bounded(seed, 0, 4294967295, "Seed")))
    if 0 < cfg["source_radius"] < d * (1 + cfg["variation"]):
        raise ValueError("SourceRadius must be 0 (fill box) or at least one maximum diameter.")
    return json.dumps(cfg, sort_keys=True, separators=(",", ":"))


def read_configuration(model):
    cfg = json.loads(str(model))
    if cfg.get("version") != VERSION:
        raise ValueError("Recompute component 01 with the matching particle module.")
    return cfg


def initial_particles(cfg):
    """Loose, non-overlapping layers; no all-pairs placement/rejection loop."""
    rng = np.random.default_rng(cfg["seed"])
    n = cfg["count"]
    radius = 0.5 * cfg["diameter"] * rng.uniform(1 - cfg["variation"],
                                                 1 + cfg["variation"], n)
    rmax = 0.5 * cfg["diameter"] * (1 + cfg["variation"])
    pitch = 2.08 * rmax
    side, sr = cfg["size"], cfg["source_radius"]
    extent = (sr if sr > 0 else side / 2) - rmax - 0.02 * pitch
    k = max(0, int(math.floor(extent / pitch)))
    a = np.arange(-k, k + 1, dtype=float) * pitch
    xx, yy = np.meshgrid(a, a)
    xy = np.column_stack((xx.ravel(), yy.ravel()))
    if sr > 0:
        xy = xy[np.sum(xy * xy, axis=1) <= extent * extent]
    if len(xy) == 0:
        xy = np.zeros((1, 2))
    p = np.empty((n, 3), dtype=float)
    for layer, start in enumerate(range(0, n, len(xy))):
        take = min(len(xy), n - start)
        chosen = xy[rng.permutation(len(xy))[:take]]
        p[start:start + take, :2] = side / 2 + chosen + rng.uniform(-0.006, 0.006, (take, 2)) * pitch
        p[start:start + take, 2] = cfg["drop_height"] + rmax + layer * pitch
    return p, radius


@njit(cache=False, nogil=True)
def _hash_grid_pairs(p, r, skin, max_links):
    n = len(r)
    width = 2 * np.max(r) + skin
    cells = np.floor(p / width).astype(np.int64)
    table_size = 1
    while table_size < max(64, 4*n):
        table_size *= 2
    head = np.full(table_size, -1, dtype=np.int64)
    next_id = np.empty(n, dtype=np.int64)
    mask = table_size - 1
    for i in range(n):
        x,y,z = cells[i,0],cells[i,1],cells[i,2]
        key = ((x*73856093) ^ (y*19349663) ^ (z*83492791)) & mask
        next_id[i],head[key] = head[key],i
    aa,bb = [],[]
    for i in range(n):
        for dx in range(-1,2):
            x = cells[i,0]+dx
            for dy in range(-1,2):
                y = cells[i,1]+dy
                for dz in range(-1,2):
                    z = cells[i,2]+dz
                    key = ((x*73856093) ^ (y*19349663) ^ (z*83492791)) & mask
                    j = head[key]
                    while j >= 0:
                        if j > i and cells[j,0] == x and cells[j,1] == y and cells[j,2] == z:
                            reach = r[i]+r[j]+skin
                            if (abs(p[i,0]-p[j,0]) <= reach and abs(p[i,1]-p[j,1]) <= reach
                                    and abs(p[i,2]-p[j,2]) <= reach):
                                aa.append(i)
                                bb.append(j)
                                if len(aa) > max_links:
                                    raise RuntimeError("Too many neighbours: reset severely crowded input.")
                        j = next_id[j]
    return np.asarray(aa,dtype=np.int64),np.asarray(bb,dtype=np.int64)


def grid_pairs(positions, radii, skin=0.0, max_links=2000000):
    """Hashed spatial grid; same and 26 adjacent cells; AABB broad phase.

    Cell width >= largest diameter + skin. Each unordered candidate appears
    once. Expanded AABBs make the list reusable until either end moves skin/2.
    No dense n*n matrix. Near-uniform distributions cost roughly O(n + links).
    Extremely concentrated inputs can still have quadratic candidate counts.
    """
    p, r = np.asarray(positions, dtype=float), np.asarray(radii, dtype=float)
    n = len(r)
    if n < 2:
        return np.empty(0, dtype=np.intp), np.empty(0, dtype=np.intp)
    if not np.isfinite(p).all() or np.max(np.abs(p)) / (2*r.max()+skin) > 1e9:
        raise ValueError("Non-finite or excessively large grid coordinates.")
    return _hash_grid_pairs(p, r, float(skin), int(max_links))


@njit(cache=False, nogil=True)
def _contact_sweep(p, old, r, inverse_mass, a, b, friction, reverse):
    contacts = 0
    for kk in range(len(a)):
        k = len(a)-kk-1 if reverse else kk
        i,j = a[k],b[k]
        dx,dy,dz = p[i,0]-p[j,0],p[i,1]-p[j,1],p[i,2]-p[j,2]
        rr = r[i]+r[j]
        d2 = dx*dx+dy*dy+dz*dz
        if d2 >= rr*rr:
            continue
        contacts += 1
        d = math.sqrt(d2)
        if d > 1e-12:
            nx,ny,nz = dx/d,dy/d,dz/d
        else:
            axis = (i*13+j*7)%3
            nx = 1.0 if axis == 0 else 0.0
            ny = 1.0 if axis == 1 else 0.0
            nz = 1.0 if axis == 2 else 0.0
        depth = rr-d
        fi = inverse_mass[i]/(inverse_mass[i]+inverse_mass[j])
        fj = 1-fi
        p[i,0] += fi*depth*nx
        p[i,1] += fi*depth*ny
        p[i,2] += fi*depth*nz
        p[j,0] -= fj*depth*nx
        p[j,1] -= fj*depth*ny
        p[j,2] -= fj*depth*nz
        tx = (p[i,0]-old[i,0])-(p[j,0]-old[j,0])
        ty = (p[i,1]-old[i,1])-(p[j,1]-old[j,1])
        tz = (p[i,2]-old[i,2])-(p[j,2]-old[j,2])
        dot = tx*nx+ty*ny+tz*nz
        tx,ty,tz = tx-dot*nx,ty-dot*ny,tz-dot*nz
        length = math.sqrt(tx*tx+ty*ty+tz*tz)
        if length > 1e-12:
            scale = 1.0 if length <= friction*depth else min(0.8*friction*depth/length,1.0)
            p[i,0] -= fi*scale*tx
            p[i,1] -= fi*scale*ty
            p[i,2] -= fi*scale*tz
            p[j,0] += fj*scale*tx
            p[j,1] += fj*scale*ty
            p[j,2] += fj*scale*tz
    return contacts


@njit(cache=False, nogil=True)
def _velocity_solve(velocity, incoming, p, r, inverse_mass, a, b, normals,
                    friction, bounce, speed_limit, walls, side, iterations, tolerance):
    """Sequential impulses, accumulated Coulomb friction and restitution.

    Position depenetration is deliberately NOT converted to velocity: correcting
    accumulated compression must not launch grains or create kinetic energy.
    """
    count = len(a)
    normal_impulse = np.zeros(count)
    tangent_impulse = np.zeros((count,3))
    targets = np.zeros(count)
    for k in range(count):
        vn = 0.0
        for axis in range(3):
            vn += (incoming[a[k],axis]-incoming[b[k],axis])*normals[k,axis]
        if vn < -speed_limit:
            targets[k] = -bounce*vn
    planes = 5 if walls else 1
    ground_impulse = np.zeros((len(p),planes))
    ground_tangent = np.zeros((len(p),planes,3))
    axes = np.array([2,0,0,1,1])
    signs = np.array([1,1,-1,1,-1])
    for iteration in range(iterations):
        for kk in range(count):
            k = count-kk-1 if iteration%2 else kk
            i,j = a[k],b[k]
            wi,wj = inverse_mass[i],inverse_mass[j]
            vn = 0.0
            for axis in range(3):
                vn += (velocity[i,axis]-velocity[j,axis])*normals[k,axis]
            new_impulse = max(0.0,normal_impulse[k]+(targets[k]-vn)/(wi+wj))
            change = new_impulse-normal_impulse[k]
            normal_impulse[k] = new_impulse
            for axis in range(3):
                velocity[i,axis] += wi*change*normals[k,axis]
                velocity[j,axis] -= wj*change*normals[k,axis]
            vn = 0.0
            for axis in range(3):
                vn += (velocity[i,axis]-velocity[j,axis])*normals[k,axis]
            trial = np.empty(3)
            length2 = 0.0
            for axis in range(3):
                vt = velocity[i,axis]-velocity[j,axis]-vn*normals[k,axis]
                trial[axis] = tangent_impulse[k,axis]-vt/(wi+wj)
                length2 += trial[axis]*trial[axis]
            length = math.sqrt(length2)
            scale = 1.0
            if length > friction*new_impulse and length > 1e-12:
                scale = 0.8*friction*new_impulse/length
            for axis in range(3):
                new_t = trial[axis]*scale
                delta = new_t-tangent_impulse[k,axis]
                tangent_impulse[k,axis] = new_t
                velocity[i,axis] += wi*delta
                velocity[j,axis] -= wj*delta
        for i in range(len(p)):
            wi = inverse_mass[i]
            for plane in range(planes):
                axis,sign = axes[plane],signs[plane]
                coordinate = side if sign == -1 else 0.0
                if sign*(p[i,axis]-coordinate)-r[i] > tolerance:
                    continue
                initial = sign*incoming[i,axis]
                target = -bounce*initial if initial < -speed_limit else 0.0
                vn = sign*velocity[i,axis]
                new_impulse = max(0.0,ground_impulse[i,plane]+(target-vn)/wi)
                velocity[i,axis] += sign*wi*(new_impulse-ground_impulse[i,plane])
                ground_impulse[i,plane] = new_impulse
                trial = np.empty(3)
                length2 = 0.0
                for d in range(3):
                    trial[d] = 0.0 if d == axis else ground_tangent[i,plane,d]-velocity[i,d]/wi
                    length2 += trial[d]*trial[d]
                length = math.sqrt(length2)
                scale = 1.0
                if length > friction*new_impulse and length > 1e-12:
                    scale = 0.8*friction*new_impulse/length
                for d in range(3):
                    new_t = trial[d]*scale
                    velocity[i,d] += wi*(new_t-ground_tangent[i,plane,d])
                    ground_tangent[i,plane,d] = new_t
    return velocity


class GranularState:
    def __init__(self, model):
        self.model = str(model)
        self.config = read_configuration(model)
        self.positions, self.radii = initial_particles(self.config)
        self.velocity = np.zeros_like(self.positions)
        self.inverse_mass = (0.5 * self.config["diameter"] / self.radii) ** 3
        self.frame = 0
        self.time = 0.0
        self.revision = 0
        self.sleeping = False
        self.quiet_time = 0.0
        self.skin = 0.6 * float(self.radii.min())
        self._pair_reference = None
        self._pairs = (np.empty(0, dtype=np.intp), np.empty(0, dtype=np.intp))
        self._control_signature = None
        self.stats = dict(core_ms=0.0, substeps=0, rebuilds=0, candidates=0,
                          contacts=0, max_overlap=0.0, max_speed=0.0)

    @classmethod
    def from_arrays(cls, positions, radii, size=100.0, walls=False):
        """Numerical validation / controlled experiments without Rhino."""
        r = np.asarray(radii, dtype=float)
        state = cls(configuration(count=len(r), diameter=2 * float(r.mean()),
                                  variation=0, size=size, source_radius=0,
                                  drop_height=0, walls=walls))
        p = np.asarray(positions, dtype=float)
        if p.shape != (len(r), 3) or np.any(r <= 0) or not np.isfinite(p).all():
            raise ValueError("Expected finite Nx3 positions and positive N radii.")
        state.positions, state.radii = p.copy(), r.copy()
        state.velocity = np.zeros_like(p)
        state.inverse_mass = (float(r.mean()) / r) ** 3
        state.skin = 0.6 * float(r.min())
        return state

    def wake(self):
        self.sleeping = False
        self.quiet_time = 0.0

    def knock(self, x=None, y=None, radius=20.0, speed=150.0):
        """Local upward impulse on grains touching the ground; not a plate FEM.

        speed is a velocity increment in mm/s. Radius is Gaussian sigma.
        Ground stays at z=0. Grain-grain contacts transmit the impulse upward.
        """
        radius = bounded(radius, 0.01, 10000, "KnockRadius")
        speed = bounded(speed, 0, 3000, "KnockSpeed")
        x = self.config["size"] / 2 if x is None else float(x)
        y = self.config["size"] / 2 if y is None else float(y)
        if not math.isfinite(x + y):
            raise ValueError("Knock position must be finite.")
        p, r = self.positions, self.radii
        grounded = p[:, 2] - r <= 0.04 * r
        d2 = (p[:, 0] - x) ** 2 + (p[:, 1] - y) ** 2
        self.velocity[grounded, 2] += speed * np.exp(-0.5 * d2[grounded] / radius ** 2)
        self.wake()
        self.revision += 1
        return int(np.count_nonzero(grounded))

    def _ensure_pairs(self, p):
        if (self._pair_reference is None or
                np.max(np.sum((p - self._pair_reference) ** 2, axis=1)) >= (0.499 * self.skin) ** 2):
            self._pairs = grid_pairs(p, self.radii, self.skin)
            self._pair_reference = p.copy()
            self.stats["rebuilds"] += 1
        self.stats["candidates"] = max(self.stats["candidates"], len(self._pairs[0]))
        return self._pairs

    def _contacts(self, p, allowance=0.0):
        a, b = self._ensure_pairs(p)
        delta = p[a] - p[b]
        d2 = np.sum(delta * delta, axis=1)
        total_r = self.radii[a] + self.radii[b]
        keep = d2 < (total_r + allowance) ** 2
        a, b, delta, d2, total_r = a[keep], b[keep], delta[keep], d2[keep], total_r[keep]
        d = np.sqrt(d2)
        normal = delta / np.maximum(d[:, None], 1e-12)
        zero = d < 1e-12
        if np.any(zero):
            normal[zero] = 0
            normal[np.flatnonzero(zero), (a[zero] * 13 + b[zero] * 7) % 3] = 1
        return a, b, normal, total_r - d

    def _boundary_positions(self, p, old, friction):
        """Analytic floor/walls; ground is enforced at the grain bottom."""
        planes = [(2, 1, 0.0)]
        if self.config["walls"]:
            side = self.config["size"]
            planes.extend([(0, 1, 0.0), (0, -1, side), (1, 1, 0.0), (1, -1, side)])
        for axis, sign, coordinate in planes:
            gap = sign * (p[:, axis] - coordinate) - self.radii
            ids = np.flatnonzero(gap < 0)
            if not len(ids):
                continue
            depth = -gap[ids]
            p[ids, axis] += sign * depth
            tangent = p[ids] - old[ids]
            tangent[:, axis] = 0
            length = np.linalg.norm(tangent, axis=1)
            cap = np.where(length <= friction * depth, length, 0.8 * friction * depth)
            p[ids] -= tangent * np.minimum(1, cap / np.maximum(length, 1e-12))[:, None]

    def _substep(self, dt, gravity, friction, bounce, drag, iterations):
        old = self.positions.copy()
        self.velocity[:, 2] -= gravity * dt
        self.velocity *= math.exp(-drag * dt)
        incoming = self.velocity.copy()
        p = old + dt * incoming
        peak_contacts = 0
        for iteration in range(iterations):
            self._boundary_positions(p, old, friction)
            a, b = self._ensure_pairs(p)
            contacts = _contact_sweep(p, old, self.radii, self.inverse_mass, a, b,
                                      friction, bool(iteration % 2))
            peak_contacts = max(peak_contacts, contacts)
            if not contacts:
                break
        self._boundary_positions(p, old, friction)
        # Exact z>=radius even after the last particle contact; never clip at z=0.
        p[:, 2] = np.maximum(p[:, 2], self.radii)
        if self.config["walls"]:
            p[:, :2] = np.clip(p[:, :2], self.radii[:, None],
                               self.config["size"] - self.radii[:, None])
        # Split position correction from physical velocity to avoid artificial
        # energy from resolving finite-iteration penetrations in dense piles.
        self.velocity = incoming.copy()
        speed_limit = 0.25 * math.sqrt(max(gravity, 1.0) * float(self.radii.min()))
        tolerance = 0.02 * float(self.radii.min())
        a, b, normal, depth = self._contacts(p, allowance=tolerance)
        self.velocity = _velocity_solve(self.velocity, incoming, p, self.radii,
            self.inverse_mass, a, b, normal, friction, bounce, speed_limit,
            self.config["walls"],self.config["size"],iterations,tolerance)
        self.positions = p
        self.stats["contacts"] = max(self.stats["contacts"], peak_contacts)
        self.stats["max_overlap"] = max(0.0, float(depth.max()) if len(depth) else 0.0)

    def advance(self, frame_dt=1.0 / 60.0, substeps=4, iterations=24,
                friction=0.8, bounce=0.03, gravity=9810.0, drag=0.08, sleep=True):
        """One fixed-duration frame, adaptively subdivided for fast grains.

        At most 0.35*smallest-radius predicted travel per substep. This is a
        discrete, conservative time-step strategy, not exact swept CCD.
        A work guard rejects an excessive request before advancing the frame,
        rather than silently skipping time or dropping collision candidates.
        """
        frame_dt = bounded(frame_dt, 0.0001, 0.05, "FrameDt")
        substeps = int(bounded(substeps, 1, 64, "Substeps"))
        iterations = int(bounded(iterations, 1, 80, "Iterations"))
        friction = bounded(friction, 0, 2, "Friction")
        bounce = bounded(bounce, 0, 1, "Bounce")
        gravity = bounded(gravity, 0, 100000, "Gravity")
        drag = bounded(drag, 0, 20, "Drag")
        signature = (substeps, iterations, friction, bounce, gravity, drag, bool(sleep))
        if signature != self._control_signature:
            self.wake()
            self._control_signature = signature
        started = time.perf_counter()
        self.stats.update(substeps=0, rebuilds=0, candidates=0, contacts=0)
        if self.sleeping and sleep:
            self.time += frame_dt
            self.frame += 1
            self.stats["max_speed"] = 0.0
            self.stats["core_ms"] = 1000 * (time.perf_counter() - started)
            return self.stats
        travel = 0.35 * float(self.radii.min())
        speed = float(np.linalg.norm(self.velocity, axis=1).max())
        # Equal-sized substeps avoid a tiny final remainder converting a modest
        # positional correction into an enormous velocity. Include gravity over
        # the entire frame as a conservative free-flight speed bound.
        step_count = max(substeps, int(math.ceil(frame_dt * (speed + gravity * frame_dt) / travel)))
        if step_count > 512:
            raise RuntimeError("More than 512 safe substeps needed. Reduce speed, drop height or FrameDt.")
        dt = frame_dt / step_count
        for _ in range(step_count):
            self._substep(dt, gravity, friction, bounce, drag, iterations)
            self.time += dt
            self.stats["substeps"] += 1
        self.frame += 1
        self.revision += 1
        self.stats["max_speed"] = float(np.linalg.norm(self.velocity, axis=1).max())
        quiet_speed = 0.03 * math.sqrt(max(gravity, 1.0) * float(self.radii.min()))
        if (sleep and self.stats["max_speed"] < quiet_speed and
                self.stats["max_overlap"] < 0.04 * float(self.radii.min())):
            self.quiet_time += frame_dt
            if self.quiet_time >= 0.35:
                self.sleeping = True
                self.velocity.fill(0)
        else:
            self.quiet_time = 0.0
        if not np.isfinite(self.positions).all() or not np.isfinite(self.velocity).all():
            raise RuntimeError("Non-finite particle state; Reset and reduce the time step.")
        self.stats["core_ms"] = 1000 * (time.perf_counter() - started)
        return self.stats

    def snapshot(self):
        return dict(version=VERSION, frame=self.frame, time=self.time,
                    config=dict(self.config), positions=self.positions.copy(), radii=self.radii.copy())


_ICO = {}


def sphere_template(detail=0):
    detail = int(bounded(detail, 0, 1, "Detail"))
    if detail in _ICO:
        return _ICO[detail]
    t = (1 + math.sqrt(5)) / 2
    vertices = [(-1,t,0),(1,t,0),(-1,-t,0),(1,-t,0),
                (0,-1,t),(0,1,t),(0,-1,-t),(0,1,-t),
                (t,0,-1),(t,0,1),(-t,0,-1),(-t,0,1)]
    faces = [(0,11,5),(0,5,1),(0,1,7),(0,7,10),(0,10,11),
             (1,5,9),(5,11,4),(11,10,2),(10,7,6),(7,1,8),
             (3,9,4),(3,4,2),(3,2,6),(3,6,8),(3,8,9),
             (4,9,5),(2,4,11),(6,2,10),(8,6,7),(9,8,1)]
    if detail:
        mids = {}
        def middle(a, b):
            key = tuple(sorted((a, b)))
            if key not in mids:
                mids[key] = len(vertices)
                vertices.append(tuple((np.asarray(vertices[a]) + vertices[b]) / 2))
            return mids[key]
        refined = []
        for a,b,c in faces:
            ab,bc,ca = middle(a,b),middle(b,c),middle(c,a)
            refined.extend([(a,ab,ca),(b,bc,ab),(c,ca,bc),(ab,bc,ca)])
        faces = refined
    v = np.asarray(vertices, dtype=float)
    v /= np.linalg.norm(v, axis=1)[:, None]
    f = np.asarray(faces, dtype=np.int32)
    _ICO[detail] = v, f
    return v, f


def mesh_arrays(positions, radii, detail=0):
    v, f = sphere_template(detail)
    p, r = np.asarray(positions), np.asarray(radii)
    vertices = (p[:, None, :] + r[:, None, None] * v[None, :, :]).reshape(-1, 3)
    faces = (f[None, :, :] + len(v) * np.arange(len(p))[:, None, None]).reshape(-1, 3)
    return vertices, faces


def rhino_mesh(positions, radii, detail=0):
    import Rhino.Geometry as rg
    from System.Collections.Generic import List
    vertices, faces = mesh_arrays(positions, radii, detail)
    pts, triangles = List[rg.Point3f](), List[rg.MeshFace]()
    for x,y,z in vertices:
        pts.Add(rg.Point3f(float(x),float(y),float(z)))
    for a,b,c in faces:
        triangles.Add(rg.MeshFace(int(a),int(b),int(c)))
    mesh = rg.Mesh()
    mesh.Vertices.AddVertices(pts)
    mesh.Faces.AddFaces(triangles)
    mesh.Normals.ComputeNormals()
    mesh.Compact()
    return mesh


def rhino_hitboxes(positions, radii):
    import Rhino.Geometry as rg
    return [rg.Box(rg.BoundingBox(rg.Point3d(float(x-r),float(y-r),float(z-r)),
                                 rg.Point3d(float(x+r),float(y+r),float(z+r))))
            for (x,y,z),r in zip(positions,radii)]


# Version 2: prescribed modal plate coupled to the individual-grain solver.
# The original flat-floor class above remains for regression tests only.
COUPLED_VERSION = "2.0.0"


def plate_configuration(hz=88.0, size=30.0, amplitude=0.3, damping=0.01,
                        plate_c=5.5, ratio=1.0, mix=0.0):
    c = dict(kind="cdf_cymatic_plate", version=COUPLED_VERSION,
             hz=bounded(hz,20,2600,"Hz"), size=bounded(size,1,10000,"Size"),
             amplitude=bounded(amplitude,0,2,"Amplitude"),
             damping=bounded(damping,.001,.2,"Damping"),
             plate_c=bounded(plate_c,1,100,"PlateC"),
             ratio=bounded(ratio,.125,4,"Ratio"), mix=bounded(mix,0,1,"Mix"))
    if c["mix"] > 0 and not 20 <= c["hz"]*c["ratio"] <= 4096:
        raise ValueError("The second tone Hz*Ratio must be between 20 and 4096 Hz.")
    return json.dumps(c,sort_keys=True,separators=(",",":"))


def read_plate(model):
    c = json.loads(str(model))
    if c.get("kind") != "cdf_cymatic_plate" or c.get("version") != COUPLED_VERSION:
        raise ValueError("Connect PlateModel from the new 01 Plate Sound component.")
    return c


def modal_response(frequency, plate_c=5.5, damping=.01, slots=4):
    """Same symmetric, centre-driven modal basis as the original CDF Cymatica.

    f_nm = C(n²+m²); complex coefficients preserve relative phase and sign.
    Normalization leaves Amplitude as a separate displacement control.
    """
    groups = {}
    for n in range(2,int(math.sqrt(4480.0/plate_c))+1,2):
        for m in range(0,n+1,2):
            eigenvalue = n*n+m*m
            natural_hz = plate_c*eigenvalue
            if natural_hz > 4480:
                break
            mass = 1.0 if m == 0 or m == n else .5
            excitation = 2.0*(-1.0)**((n+m)//2)
            response = (excitation/mass)/complex(natural_hz**2-frequency**2,
                                                damping*natural_hz*frequency)
            groups.setdefault(eigenvalue,[]).append(dict(n=n,m=m,
                natural_hz=natural_hz,response=response))
    ordered = sorted(groups.values(),key=lambda g:(-max(abs(v["response"]) for v in g),g[0]["natural_hz"]))
    selected = []
    for group in ordered:
        if selected and len(selected)+len(group) > slots:
            break
        selected.extend(sorted(group,key=lambda v:(-abs(v["response"]),v["n"])))
        if len(selected) >= slots:
            break
    norm = math.sqrt(sum(abs(v["response"])**2 for v in selected))
    peak = max(abs(v["response"]) for v in selected)
    for mode in selected:
        mode["relative_weight"] = abs(mode["response"])/peak
        mode["coefficient"] = mode.pop("response")/norm
    return selected


@njit(cache=False,nogil=True)
def _sample_modal_grid(xy, grid, size, phase, speed_phase):
    """Bilinear height, its exact local XY derivatives, and vertical velocity."""
    out = np.zeros((len(xy),4))
    res = grid.shape[1]
    scale = (res-1)/size
    for i in range(len(xy)):
        x,y = xy[i,0],xy[i,1]
        # A flat infinite catch floor continues outside the square when walls
        # are explicitly disabled. No vibrating-field extrapolation.
        if x < 0 or y < 0 or x > size or y > size:
            continue
        u,v = x*scale,y*scale
        j,k = min(int(u),res-2),min(int(v),res-2)
        a,b = u-j,v-k
        for tone in range(grid.shape[0]):
            g00,g10 = grid[tone,k,j],grid[tone,k,j+1]
            g01,g11 = grid[tone,k+1,j],grid[tone,k+1,j+1]
            h = (1-a)*(1-b)*g00+a*(1-b)*g10+(1-a)*b*g01+a*b*g11
            hx = ((1-b)*(g10-g00)+b*(g11-g01))*scale
            hy = ((1-a)*(g01-g00)+a*(g11-g10))*scale
            out[i,0] += (h*phase[tone]).real
            out[i,1] += (hx*phase[tone]).real
            out[i,2] += (hy*phase[tone]).real
            out[i,3] += (h*speed_phase[tone]).real
    return out


class ModalPlate:
    def __init__(self, model):
        self.model = str(model)
        self.config = read_plate(model)
        c = self.config
        self.tones = [(c["hz"],1.0)]
        if c["mix"] > 0 and abs(c["ratio"]-1)>1e-10:
            self.tones.append((c["hz"]*c["ratio"],c["mix"]))
        self.responses = [modal_response(f,c["plate_c"],c["damping"]) for f,w in self.tones]
        self.max_mode = max(m["n"] for modes in self.responses for m in modes)
        self.resolution = max(129,12*self.max_mode+1)
        a = np.linspace(0,1,self.resolution)
        x,y = np.meshgrid(a,a)
        raw = []
        for modes in self.responses:
            q = np.zeros_like(x,dtype=np.complex128)
            for m in modes:
                n,k = m["n"]*np.pi,m["m"]*np.pi
                q += m["coefficient"]*(np.cos(n*x)*np.cos(k*y)+np.cos(k*x)*np.cos(n*y))
            raw.append(q)
        # One common scale preserves relative weights between both tones.
        # This gives a conservative peak envelope at the sampled plate grid.
        norm = sum(w*float(np.abs(q).max()) for (_,w),q in zip(self.tones,raw))
        self.grid = np.ascontiguousarray([c["amplitude"]*w*q/max(norm,1e-15)
                                         for (_,w),q in zip(self.tones,raw)])
        self.omega = np.array([2*np.pi*f for f,w in self.tones])
        self.max_hz = max(f for f,w in self.tones)
        self.speed_bound = sum(float(np.abs(q).max())*w for q,w in zip(self.grid,self.omega))
        self.acceleration_bound = sum(float(np.abs(q).max())*w*w for q,w in zip(self.grid,self.omega))

    def sample(self, xy, t, gain=1.0, gain_rate=0.0):
        osc = np.exp(1j*self.omega*t)
        return _sample_modal_grid(np.asarray(xy,dtype=float),self.grid,self.config["size"],
            gain*osc,(gain_rate+1j*self.omega*gain)*osc)

    def energy(self, xy):
        # RMS of independent tones; the map is diagnostic, never a force.
        result = np.zeros(len(xy))
        for i in range(len(self.tones)):
            phase = np.zeros(len(self.tones),dtype=np.complex128)
            phase[i] = 1
            real = _sample_modal_grid(xy,self.grid,self.config["size"],phase,phase*0)[:,0]
            phase[i] = 1j
            imag = _sample_modal_grid(xy,self.grid,self.config["size"],phase,phase*0)[:,0]
            result += .5*(real*real+imag*imag)
        return result

    def describe(self):
        rows = ["{} Hz | peak displacement envelope <= {} mm | Size {} mm".format(
            self.config["hz"],self.config["amplitude"],self.config["size"])]
        for (f,w),modes in zip(self.tones,self.responses):
            rows.append("{:.2f} Hz: {}".format(f,"; ".join("({},{}) at {:.1f} Hz [{:.0%}]".format(
                m["n"],m["m"],m["natural_hz"],m["relative_weight"]) for m in modes)))
        rows.append("Amplitude is displacement, not loudspeaker volume. Damping changes relative modal response.")
        return "\n".join(rows)


def grain_configuration(plate_model, count=600, diameter=0.7, variation=.12,
                        seed=1, walls=True, points=None):
    """All centres start at (x,y,r). Never add layers or a drop height."""
    size = read_plate(plate_model)["size"]
    count = int(bounded(count,1,20000,"Count"))
    diameter = bounded(diameter,.05,size/5,"Diameter")
    variation = bounded(variation,0,.35,"Variation")
    seed = int(bounded(seed,0,4294967295,"Seed"))
    supplied = points is not None and len(points)>0
    if supplied:
        xy = np.asarray(points,dtype=float)
        if xy.ndim != 2 or xy.shape[1]<2 or not np.isfinite(xy).all():
            raise ValueError("Points must contain finite point coordinates.")
        count = len(xy)
        bounded(count,1,20000,"Point count")
        xy = xy[:,:2].copy()
    rng = np.random.default_rng(seed)
    r = .5*diameter*rng.uniform(1-variation,1+variation,count)
    width = 2*float(r.max())
    bins = {}
    def nearby(x,y):
        ix,iy = int(x//width),int(y//width)
        for dx in (-1,0,1):
            for dy in (-1,0,1):
                for j in bins.get((ix+dx,iy+dy),[]):
                    yield j
    if not supplied:
        xy = np.zeros((count,2))
        # Largest grains first improves packing; each attempt uses local bins.
        for i in np.argsort(-r):
            for attempt in range(4000):
                x,y = rng.uniform(r[i],size-r[i],2)
                if all((x-xy[j,0])**2+(y-xy[j,1])**2 >= (r[i]+r[j])**2
                       for j in nearby(x,y)):
                    xy[i] = (x,y)
                    bins.setdefault((int(x//width),int(y//width)),[]).append(int(i))
                    break
            else:
                raise ValueError("Cannot fit all grains in ONE non-overlapping starting layer. Reduce Count or Diameter, or increase Size. No extra layers were created.")
    else:
        for i,(x,y) in enumerate(xy):
            if not (r[i] <= x <= size-r[i] and r[i] <= y <= size-r[i]):
                raise ValueError("Point {} is too close to/outside the plate edge for its radius. Use an inset Populate 2D boundary.".format(i))
            for j in nearby(x,y):
                if (x-xy[j,0])**2+(y-xy[j,1])**2 < (r[i]+r[j])**2-1e-12:
                    raise ValueError("Points {} and {} overlap as grains. Reduce Diameter or spread/cull the supplied points; XY coordinates are preserved.".format(j,i))
            bins.setdefault((int(x//width),int(y//width)),[]).append(i)
    c = dict(kind="cdf_cymatic_grains",version=COUPLED_VERSION,size=size,count=count,
             diameter=diameter,variation=variation,seed=seed,walls=bool(walls),
             positions=np.column_stack((xy,r)).tolist(),radii=r.tolist(),supplied_xy=supplied)
    return json.dumps(c,sort_keys=True,separators=(",",":"))


@njit(cache=False,nogil=True,inline="always")
def _dot3(a,b):
    # Avoid a hidden SciPy/BLAS dependency for a three-number dot product.
    return a[0]*b[0]+a[1]*b[1]+a[2]*b[2]


@njit(cache=False,nogil=True)
def _moving_boundary_positions(p,old,r,origin,normal,plate_velocity,dt,friction,walls,side):
    for i in range(len(r)):
        n = normal[i]
        gap = (p[i,0]-origin[i,0])*n[0]+(p[i,1]-origin[i,1])*n[1]+(p[i,2]-origin[i,2])*n[2]-r[i]
        if gap < 0:
            depth = -gap
            p[i] += depth*n
            tangent = p[i]-old[i]
            tangent[2] -= dt*plate_velocity[i]
            tangent -= _dot3(tangent,n)*n
            length = math.sqrt(_dot3(tangent,tangent))
            if length > 1e-12:
                scale = 1.0 if length <= friction*depth else min(1.0,.8*friction*depth/length)
                p[i] -= scale*tangent
        if walls:
            for axis in range(2):
                p[i,axis] = max(r[i],min(side-r[i],p[i,axis]))


@njit(cache=False,nogil=True)
def _moving_velocity_solve(velocity,incoming,p,r,inverse_mass,a,b,normals,
        friction,bounce,speed_limit,walls,side,iterations,tolerance,plate_normal,plate_speed,plate_gap):
    count = len(a)
    normal_impulse = np.zeros(count)
    tangent_impulse = np.zeros((count,3))
    targets = np.zeros(count)
    for k in range(count):
        vn = _dot3(incoming[a[k]]-incoming[b[k]],normals[k])
        if vn < -speed_limit:
            targets[k] = -bounce*vn
    planes = 5 if walls else 1
    boundary_impulse = np.zeros((len(p),planes))
    boundary_tangent = np.zeros((len(p),planes,3))
    axes = np.array([2,0,0,1,1])
    signs = np.array([1,1,-1,1,-1])
    for iteration in range(iterations):
        max_velocity_change = 0.0
        for kk in range(count):
            k = count-kk-1 if iteration%2 else kk
            i,j = a[k],b[k]
            wi,wj = inverse_mass[i],inverse_mass[j]
            n = normals[k]
            vn = _dot3(velocity[i]-velocity[j],n)
            new_j = max(0.0,normal_impulse[k]+(targets[k]-vn)/(wi+wj))
            change = new_j-normal_impulse[k]
            max_velocity_change = max(max_velocity_change,abs(change)*(wi+wj))
            normal_impulse[k] = new_j
            velocity[i] += wi*change*n
            velocity[j] -= wj*change*n
            rel = velocity[i]-velocity[j]
            tangent = rel-_dot3(rel,n)*n
            trial = tangent_impulse[k]-tangent/(wi+wj)
            length = math.sqrt(_dot3(trial,trial))
            if length > friction*new_j and length > 1e-12:
                trial *= .8*friction*new_j/length
            delta = trial-tangent_impulse[k]
            max_velocity_change = max(max_velocity_change,math.sqrt(_dot3(delta,delta))*(wi+wj))
            tangent_impulse[k] = trial
            velocity[i] += wi*delta
            velocity[j] -= wj*delta
        for i in range(len(p)):
            wi = inverse_mass[i]
            for plane in range(planes):
                surface_v = np.zeros(3)
                if plane == 0:
                    if plate_gap[i] > 1e-6*max(1.0,r[i]):
                        continue
                    n = plate_normal[i]
                    surface_v[2] = plate_speed[i]
                else:
                    axis,sign = axes[plane],signs[plane]
                    coordinate = side if sign == -1 else 0.0
                    if sign*(p[i,axis]-coordinate)-r[i] > tolerance:
                        continue
                    n = np.zeros(3)
                    n[axis] = sign
                initial = _dot3(incoming[i]-surface_v,n)
                target = -bounce*initial if initial < -speed_limit else 0.0
                vn = _dot3(velocity[i]-surface_v,n)
                new_j = max(0.0,boundary_impulse[i,plane]+(target-vn)/wi)
                max_velocity_change = max(max_velocity_change,abs(new_j-boundary_impulse[i,plane])*wi)
                velocity[i] += wi*(new_j-boundary_impulse[i,plane])*n
                boundary_impulse[i,plane] = new_j
                rel = velocity[i]-surface_v
                tangent = rel-_dot3(rel,n)*n
                trial = boundary_tangent[i,plane]-tangent/wi
                length = math.sqrt(_dot3(trial,trial))
                if length > friction*new_j and length > 1e-12:
                    trial *= .8*friction*new_j/length
                delta = trial-boundary_tangent[i,plane]
                max_velocity_change = max(max_velocity_change,math.sqrt(_dot3(delta,delta))*wi)
                boundary_tangent[i,plane] = trial
                velocity[i] += wi*delta
        if max_velocity_change < 1e-7:
            break
    return velocity


def _smooth_transition(t,start,duration):
    q = min(1.0,max(0.0,(t-start)/duration))
    return q*q*(3-2*q),6*q*(1-q)/duration


class CymaticState(GranularState):
    def __init__(self,grain_model,plate_model):
        c = json.loads(str(grain_model))
        if c.get("kind") != "cdf_cymatic_grains" or c.get("version") != COUPLED_VERSION:
            raise ValueError("Connect GrainModel from the new 02 Grain Setup component.")
        self.model,self.config = str(grain_model),c
        self.positions = np.asarray(c["positions"],dtype=float)
        self.radii = np.asarray(c["radii"],dtype=float)
        self.velocity = np.zeros_like(self.positions)
        self.inverse_mass = (.5*c["diameter"]/self.radii)**3
        self.frame,self.time,self.revision = 0,0.0,0
        self.sleeping,self.quiet_time = False,0.0
        self.skin = .6*float(self.radii.min())
        self._pair_reference = None
        self._pairs = (np.empty(0,dtype=np.intp),np.empty(0,dtype=np.intp))
        self._control_signature = None
        self.stats = dict(core_ms=0.,substeps=0,rebuilds=0,candidates=0,contacts=0,
                         max_overlap=0.,max_speed=0.,min_plate_gap=0.,advanced=0.,drive_on=False)
        self.plate = ModalPlate(plate_model)
        if abs(self.plate.config["size"]-c["size"])>1e-9:
            raise ValueError("Plate and grains must use the same Size.")
        self._parts = [(self.plate,1.0,1.0)]
        self._blend_start,self._blend_duration = 0.,.1
        self._gate_from,self._gate_to,self._gate_start,self._gate_duration = 0.,0.,0.,.1

    def _gate(self,t):
        s,ds = _smooth_transition(t,self._gate_start,self._gate_duration)
        return (self._gate_from+(self._gate_to-self._gate_from)*s,
                (self._gate_to-self._gate_from)*ds)

    def set_sound(self,on,fade=.1):
        target = 1.0 if on else 0.0
        if target != self._gate_to:
            self._gate_from = self._gate(self.time)[0]
            self._gate_to,self._gate_start = target,self.time
            self._gate_duration = bounded(fade,.01,2,"Fade")
            self.wake()

    def set_plate(self,model,fade=.1):
        if str(model) == self.plate.model:
            return False
        replacement = ModalPlate(model)
        if abs(replacement.config["size"]-self.config["size"])>1e-9:
            raise ValueError("Size changed: recompute 02 Grain Setup to reset the layer.")
        s,_ = _smooth_transition(self.time,self._blend_start,self._blend_duration)
        parts = [(p,a+(b-a)*s,0.) for p,a,b in self._parts if a+(b-a)*s>1e-12]
        self.plate = replacement
        self._parts = parts+[(replacement,0.,1.)]
        self._blend_start,self._blend_duration = self.time,bounded(fade,.01,2,"Fade")
        self.wake()
        return True

    def sample_plate(self,xy,t=None):
        t = self.time if t is None else float(t)
        xy = np.asarray(xy,dtype=float)
        result = np.zeros((len(xy),4))
        gate,gate_rate = self._gate(t)
        s,ds = _smooth_transition(t,self._blend_start,self._blend_duration)
        for plate,a,b in self._parts:
            weight,rate = a+(b-a)*s,(b-a)*ds
            gain,gain_rate = gate*weight,gate_rate*weight+gate*rate
            if abs(gain)+abs(gain_rate)>1e-15:
                result += plate.sample(xy,t,gain,gain_rate)
        return result

    def _surface_data(self,p,t):
        sample = self.sample_plate(p[:,:2],t)
        normal = np.column_stack((-sample[:,1],-sample[:,2],np.ones(len(p))))
        normal /= np.linalg.norm(normal,axis=1)[:,None]
        origin = p.copy()
        origin[:,2] = sample[:,0]
        return sample,normal,origin

    def _coupled_substep(self,dt,gravity,friction,bounce,drag,iterations):
        old = self.positions.copy()
        self.velocity[:,2] -= gravity*dt
        self.velocity *= math.exp(-drag*dt)
        incoming = self.velocity.copy()
        p = old+dt*incoming
        t = self.time+dt
        sample,normal,origin = self._surface_data(p,t)
        peak = 0
        for iteration in range(iterations):
            _moving_boundary_positions(p,old,self.radii,origin,normal,sample[:,3],dt,
                friction,self.config["walls"],self.config["size"])
            a,b = self._ensure_pairs(p)
            contacts = _contact_sweep(p,old,self.radii,self.inverse_mass,a,b,friction,bool(iteration%2))
            peak = max(peak,contacts)
            if not contacts:
                break
        if self.config["walls"]:
            p[:,:2] = np.clip(p[:,:2],self.radii[:,None],self.config["size"]-self.radii[:,None])
        # Resample after XY contact corrections, then enforce the local tangent
        # sphere constraint exactly in Z. This is a small-grain approximation
        # to curved-surface contact, not a global sphere/heightfield distance.
        sample,normal,origin = self._surface_data(p,t)
        p[:,2] = np.maximum(p[:,2],sample[:,0]+self.radii/normal[:,2])
        gap = (p[:,2]-sample[:,0])*normal[:,2]-self.radii
        tolerance = .01*float(self.radii.min())
        a,b,normals,depth = self._contacts(p,allowance=tolerance)
        # Gravity's ordinary support impulse is not a new bouncing impact.
        speed_limit = max(.1*math.sqrt(max(gravity,1.)*float(self.radii.min())),2*gravity*dt)
        self.velocity = _moving_velocity_solve(incoming.copy(),incoming,p,self.radii,self.inverse_mass,
            a,b,normals,friction,bounce,speed_limit,self.config["walls"],self.config["size"],
            iterations,tolerance,normal,sample[:,3],gap)
        self.positions = p
        self.stats["contacts"] = max(self.stats["contacts"],peak)
        self.stats["max_overlap"] = max(0.,float(depth.max()) if len(depth) else 0.)
        self.stats["min_plate_gap"] = float(gap.min())

    def advance(self,steps=16,cycle_samples=64,iterations=12,friction=.3,bounce=.3,
                gravity=9810.,drag=.08,sound=True,fade=.1,sleep=True):
        """A fixed amount of solver work per GH frame; time follows frequency.

        Each substep resolves at least cycle_samples per highest active tone,
        and conservatively limits grain/plate travel. There is NO frequency
        downscaling, target-node attraction, artificial shaking or dropped time.
        Display playback can be slower than physical time; Status reports dt.
        """
        steps = int(bounded(steps,1,128,"Steps"))
        cycle_samples = int(bounded(cycle_samples,16,256,"CycleSamples"))
        iterations = int(bounded(iterations,1,80,"Iterations"))
        friction = bounded(friction,0,2,"Friction")
        bounce = bounded(bounce,0,1,"Bounce")
        gravity = bounded(gravity,0,100000,"Gravity")
        drag = bounded(drag,0,20,"Drag")
        fade = bounded(fade,.01,2,"Fade")
        self.set_sound(sound,fade)
        signature = (cycle_samples,iterations,friction,bounce,gravity,drag,bool(sleep))
        if signature != self._control_signature:
            self.wake()
            self._control_signature = signature
        started = time.perf_counter()
        start_time = self.time
        self.stats.update(substeps=0,rebuilds=0,candidates=0,contacts=0)
        gate,_ = self._gate(self.time)
        active = (gate>1e-12 or self._gate_to>0) and any(p.config["amplitude"]>0 for p,a,b in self._parts)
        if active:
            self.wake()
        if self.sleeping and sleep and not active:
            self.time += steps/240.
        else:
            for _ in range(steps):
                gate,gate_rate = self._gate(self.time)
                driven = gate>1e-12 or self._gate_to>0
                fmax = max(p.max_hz for p,a,b in self._parts) if driven else 0.
                vmax = sum(p.speed_bound+3*p.config["amplitude"]/min(self._gate_duration,self._blend_duration)
                           for p,a,b in self._parts) if driven else 0.
                speed = float(np.linalg.norm(self.velocity,axis=1).max())
                dt = min(1/240.,1/(cycle_samples*fmax) if fmax>0 else 1/240.)
                dt = min(dt,.25*float(self.radii.min())/max(speed+2*vmax+gravity*dt,1e-9))
                if dt < 1e-8:
                    raise RuntimeError("Required time step is too small. Reduce Amplitude/speed and Reset.")
                self._coupled_substep(dt,gravity,friction,bounce,drag,iterations)
                self.time += dt
                self.stats["substeps"] += 1
                if self.time >= self._blend_start+self._blend_duration:
                    self._parts = [(self.plate,1.,1.)]
        self.frame += 1
        self.revision += 1
        self.stats["advanced"] = self.time-start_time
        self.stats["drive_on"] = bool(active)
        self.stats["max_speed"] = float(np.linalg.norm(self.velocity,axis=1).max())
        quiet = .02*math.sqrt(max(gravity,1.)*float(self.radii.min()))
        if sleep and not active and self.stats["max_speed"]<quiet and self.stats["max_overlap"]<.03*float(self.radii.min()):
            self.quiet_time += self.stats["advanced"]
            if self.quiet_time>=.35:
                self.sleeping = True
                self.velocity.fill(0)
        else:
            self.quiet_time = 0.
        if not np.isfinite(self.positions).all() or not np.isfinite(self.velocity).all():
            raise RuntimeError("Non-finite grain state. Reset and reduce Amplitude.")
        self.stats["core_ms"] = 1000*(time.perf_counter()-started)
        return self.stats

    def plate_arrays(self,resolution=41,mode_map=False):
        size = self.config["size"]
        resolution = max(int(resolution),4*self.plate.max_mode+1)
        axis = np.linspace(0,size,resolution)
        x,y = np.meshgrid(axis,axis)
        xy = np.column_stack((x.ravel(),y.ravel()))
        z = np.zeros(len(xy)) if mode_map else self.sample_plate(xy)[:,0]
        v = np.column_stack((xy,z))
        if mode_map:
            v[:,0] += size+10
        j,i = np.meshgrid(np.arange(resolution-1),np.arange(resolution-1))
        a = (i*resolution+j).ravel()
        f = np.concatenate((np.column_stack((a,a+1,a+resolution+1)),
                            np.column_stack((a,a+resolution+1,a+resolution))))
        energy = self.plate.energy(xy) if mode_map else None
        return v,f,energy

    def snapshot(self):
        return dict(version=COUPLED_VERSION,frame=self.frame,time=self.time,
                    config=dict(self.config),plate_model=self.plate.model,
                    positions=self.positions.copy(),radii=self.radii.copy(),
                    velocity=self.velocity.copy())


def rhino_plate(state,mode_map=False):
    import Rhino.Geometry as rg
    import System.Drawing as sd
    from System.Collections.Generic import List
    v,f,energy = state.plate_arrays(mode_map=mode_map)
    points,faces = List[rg.Point3f](),List[rg.MeshFace]()
    for x,y,z in v:
        points.Add(rg.Point3f(float(x),float(y),float(z)))
    for a,b,c in f:
        faces.Add(rg.MeshFace(int(a),int(b),int(c)))
    mesh = rg.Mesh()
    mesh.Vertices.AddVertices(points)
    mesh.Faces.AddFaces(faces)
    if energy is not None:
        q = np.sqrt(energy/max(float(energy.max()),1e-30))
        for t in q:
            mesh.VertexColors.Add(sd.Color.FromArgb(int(35+205*t),int(53+137*t),int(68+36*t)))
    mesh.Normals.ComputeNormals()
    mesh.Compact()
    return mesh

