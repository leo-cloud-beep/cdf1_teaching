"""CDF Cymatics - Rhino-independent numerical core.
Rhino 8 / Python 3 / NumPy.

Direct single-frequency cymatic relief generation.
No particle simulation or point-cloud generation.
"""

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
