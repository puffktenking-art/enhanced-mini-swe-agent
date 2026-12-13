"""Reviewed dev issue reproductions paired with tests from each original checkout."""

CHECKS: dict[str, tuple[str, str]] = {
    "marshmallow-code__marshmallow-1359": (
        "tests/test_fields.py tests/test_schema.py tests/test_deserialization.py "
        "-k 'field_inner or list_root or datetime_list or datetime_int_tuple or datetimeformat'",
        """
from datetime import datetime
from marshmallow import Schema, fields

class Times(Schema):
    times = fields.List(fields.DateTime())
    pair = fields.Tuple((fields.DateTime(), fields.Integer()))

example = "2020-05-01T12:30:00"
data = Times().load({"times": [example], "pair": [example, 1]})
assert data["times"] == [datetime(2020, 5, 1, 12, 30)]
assert data["pair"] == (data["times"][0], 1)
""",
    ),
    "marshmallow-code__marshmallow-1343": (
        "tests/test_decorators.py tests/test_schema.py -k 'validates or validator_nested_many'",
        """
from marshmallow import Schema, fields, validates

class Bar(Schema):
    value = fields.String()

    @validates("value")
    def validate_value(self, value):
        pass

class Foo(Schema):
    bar = fields.Nested(Bar)

schema = Foo()
assert not schema.validate({"bar": {"value": "ok"}})
try:
    errors = schema.validate({"bar": "invalid"})
except TypeError as error:
    if "not subscriptable" not in str(error):
        raise
    raise AssertionError("Invalid nested data must produce validation errors") from error
assert errors.get("bar"), errors
""",
    ),
    "pvlib__pvlib-python-1707": (
        "pvlib/tests/test_iam.py -k physical",
        """
from pvlib.iam import physical
import numpy as np

assert physical(aoi=100, n=1) == 0, "Expected zero for aoi=100 and n=1"
np.testing.assert_equal(physical(aoi=np.array([100., 120.]), n=1), [0., 0.])
""",
    ),
    "pvlib__pvlib-python-1072": (
        "pvlib/tests/test_temperature.py -k 'fuentes or series'",
        """
import pandas as pd
import numpy as np
from pvlib.temperature import fuentes

index = pd.date_range("2019-01-01", periods=3, freq="h")
poa = pd.Series(1000, index)
air = pd.Series(20, index)
wind = pd.Series(1, index)
naive = fuentes(poa, air, wind, noct_installed=45)
poa.index = index.tz_localize("UTC")
try:
    aware = fuentes(poa, air, wind, noct_installed=45)
except TypeError as error:
    if "Timedelta" not in str(error):
        raise
    raise AssertionError("Timezone-aware data must work like naive data") from error
np.testing.assert_allclose(aware, naive)
assert aware.index.equals(poa.index)
""",
    ),
    "pvlib__pvlib-python-1606": (
        "pvlib/tests/test_tools.py pvlib/tests/test_pvsystem.py -k 'golden_sect or test_singlediode'",
        """
import numpy as np
from pvlib.tools import _golden_sect_DataFrame

def objective(data, key):
    return -(data[key] ** 2)

for bound in (0., 2.):
    x = np.array([bound])
    try:
        value, position = _golden_sect_DataFrame({}, x, x, objective)
    except Exception as error:
        if "Iterations exceeded maximum" not in str(error):
            raise
        raise AssertionError("An equal-bound interval has only one possible position") from error
    np.testing.assert_allclose(position, x)
    np.testing.assert_allclose(value, -x**2)
""",
    ),
    "pvlib__pvlib-python-1854": (
        # multiple_array_creation includes a pre-feature assertion that single Array must raise.
        "pvlib/tests/test_pvsystem.py -k 'PVSystem_creation or multiple_array or Array__infer'",
        """
from pvlib.pvsystem import Array, FixedMount, PVSystem

array = Array(mount=FixedMount(surface_tilt=35, surface_azimuth=180))
expected = PVSystem(arrays=[array])
try:
    single = PVSystem(arrays=array)
except TypeError as error:
    if "has no len" not in str(error):
        raise
    raise AssertionError("A single Array must work like a one-element list") from error
assert single.arrays == expected.arrays
""",
    ),
    "pvlib__pvlib-python-1154": (
        "pvlib/tests/test_irradiance.py -k 'reindl or haydavies or sky_diffuse_zenith'",
        """
from pvlib.irradiance import reindl
import numpy as np

value = reindl(30, 180, 0., 0., 0., 1367., 100, 270)
assert value == 0, value
values = reindl(30, 180, np.array([0., 50.]), np.array([0., 400.]), np.array([0., 410.]),
                1367., np.array([100., 30.]), 180)
assert values[0] == 0 and np.isfinite(values[1]) and values[1] > 0, values
""",
    ),
    "pyvista__pyvista-4315": (
        "tests/test_grid.py -k rectilinear",
        """
import numpy as np
import pyvista as pv

expected = pv.RectilinearGrid(*(np.array([0, 1]) for _ in range(3)))
for sequence in ([0, 1], (0, 1)):
    try:
        grid = pv.RectilinearGrid(sequence, sequence, sequence)
    except TypeError as error:
        if "Arguments not understood" not in str(error):
            raise
        raise AssertionError("Sequence inputs should work like the equivalent arrays") from error
    np.testing.assert_array_equal(grid.points, expected.points)
""",
    ),
}
