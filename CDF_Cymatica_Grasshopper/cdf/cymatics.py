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
