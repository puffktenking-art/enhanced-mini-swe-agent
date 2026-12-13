"""Public pydicom issue reproductions and local regression selections for the dev set."""

CHECKS: dict[str, tuple[str, str]] = {
    "pydicom__pydicom-901": (
        "pydicom/tests/test_dataset.py -k 'correct_debug or tag_exception or attribute_error'",
        """
import io
import logging
from contextlib import redirect_stderr

output = io.StringIO()
logging.basicConfig(stream=output, level=logging.DEBUG)
logger = logging.getLogger("pydicom")
logger.setLevel(logging.INFO)
with redirect_stderr(output):
    import pydicom
    logger.warning("client log check")
assert output.getvalue().count("client log check") == 1, "duplicate pydicom log record"
assert logger.level == logging.INFO, "import changed the client log level"
""",
    ),
    "pydicom__pydicom-1139": (
        "pydicom/tests/test_valuerep.py::TestPersonName",
        """
from pydicom import Dataset

ds = Dataset()
ds.PatientName = "SomeName"
try:
    assert "S" in ds.PatientName and "X" not in ds.PatientName
    assert list(ds.PatientName) == list("SomeName")
except TypeError as exc:
    raise AssertionError("PersonName should support iteration and membership") from exc
""",
    ),
    "pydicom__pydicom-1256": (
        "pydicom/tests/test_json.py -k 'TestBinary or TestSequence'",
        """
from pydicom import Dataset

item = Dataset()
payload = bytes(range(256)) * 8
item.add_new(0x54001010, "OW", payload)
ds = Dataset()
ds.WaveformSequence = [item]
encoded = ds.to_json(bulk_data_element_handler=lambda elem: "memory:waveform")
if "BulkDataURI" not in encoded:
    raise RuntimeError("sample did not generate a BulkDataURI")
restored = Dataset.from_json(encoded, bulk_data_uri_handler=lambda uri: {"memory:waveform": payload}[uri])
assert restored.WaveformSequence[0].WaveformData == payload, "nested bulk data failed to round-trip"
""",
    ),
    "pydicom__pydicom-1413": (
        "pydicom/tests/test_dataelem.py::TestDataElement "
        "-k 'backslash or DSFloat_conversion or test_VM or empty_binary_values'",
        """
import io
import struct
from pydicom import Dataset

ds = Dataset()
ds.is_little_endian = True
ds.is_implicit_VR = False
# 92 includes the byte 0x5c, which separates values only in text fields.
payload = struct.pack("<3I", 1, 92, 123)
ds.add_new(0x00660040, "OL", payload)
dest = io.BytesIO()
try:
    ds.save_as(dest)
except TypeError as exc:
    if "MultiValue" not in str(exc):
        raise
    raise AssertionError("OL binary data was split into multiple values") from exc
assert dest.getvalue().endswith(payload) and ds[0x00660040].VM == 1
""",
    ),
    "pydicom__pydicom-1694": (
        "pydicom/tests/test_json.py -k 'invalid or numeric or sort_order or dumphandler'",
        """
from pydicom import Dataset
from pydicom.dataelem import RawDataElement
from pydicom.tag import Tag

ds = Dataset()
tag = Tag(0x00200013)
# Unlike 2.0, 2.5 cannot be converted to an integer without loss.
ds[tag] = RawDataElement(tag, "IS", 4, b"2.5 ", 0, False, True)
ds.PatientID = "sample"
try:
    result = ds.to_json_dict(suppress_invalid_tags=True)
except TypeError as exc:
    if "without loss" not in str(exc):
        raise
    raise AssertionError("invalid raw IS escaped suppression") from exc
assert "00200013" not in result and result["00100020"]["Value"] == ["sample"]
""",
    ),
}
