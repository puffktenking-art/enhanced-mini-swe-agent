"""Additional compatibility checks for the pydicom development cases."""

CHECKS: dict[str, str] = {
    "pydicom__pydicom-901": r"""
import io
import logging
from pydicom import config

logger = logging.getLogger("pydicom")
assert config.logger is logger and getattr(config, "debugging", None) is False
assert any(isinstance(h, logging.NullHandler) for h in logger.handlers), "need a silent library handler"
assert not any(isinstance(h, logging.StreamHandler) for h in logger.handlers), "unexpected output on import"

output = io.StringIO()
client = logging.StreamHandler(output)
client.setFormatter(logging.Formatter("client:%(message)s"))
logger.addHandler(client)
try:
    config.debug(True, default_handler=False)
    assert config.debugging and logger.level == logging.DEBUG
    logger.debug("visible")
    assert output.getvalue().splitlines() == ["client:visible"]
    assert [h for h in logger.handlers if isinstance(h, logging.StreamHandler)] == [client]
    config.debug()
    config.debug(True, True)
    streams = [h for h in logger.handlers if isinstance(h, logging.StreamHandler)]
    assert client in streams and len(streams) == 2, "one optional stream plus the client's handler"
    assert len(logger.handlers) == 2, "The library should replace its silent handler on explicit activation"
    config.debug(False, default_handler=True)
    assert logger.level == logging.WARNING and not config.debugging
    assert len(logger.handlers) == 2 and all(isinstance(h, logging.StreamHandler) for h in logger.handlers)
    config.debug(False, default_handler=False)
    assert not config.debugging and logger.level == logging.WARNING
    assert [h for h in logger.handlers if isinstance(h, logging.StreamHandler)] == [client]
    assert len(logger.handlers) == 2 and any(isinstance(h, logging.NullHandler) for h in logger.handlers)
    logger.debug("filtered")
    logger.warning("retained")
    assert output.getvalue().splitlines() == ["client:visible", "client:retained"]
except TypeError as exc:
    raise AssertionError("debug must support a separate default_handler switch") from exc
""",
    "pydicom__pydicom-1139": r"""
from pydicom.valuerep import PersonName

for raw in ("Garcia^Ana=\u5c71\u7530", b"Choi^Min", ""):
    name = PersonName(raw)
    try:
        next(name)
    except AttributeError:
        pass
    except (StopIteration, TypeError) as exc:
        raise AssertionError("next on an uninitialized PersonName must report missing iterator state") from exc
    else:
        raise AssertionError("next before iter must not implicitly begin iteration")
    expected = str(name)
    it = iter(name)
    for index, char in enumerate(expected):
        assert next(name if index % 2 == 0 else it) == char, "iteration must advance one decoded character"
    assert next(it, None) is None and next(name, None) is None
    assert list(name) == list(expected) == list(name), "a fresh traversal must restart"
    assert ("^" in name) == ("^" in expected)
    if len(expected) >= 2:
        it = iter(name)
        assert next(it) == expected[0]
        assert iter(it) is it and next(it) == expected[1], "iter(it) rewound the cursor"
        assert list(it) == list(expected[2:]), "list(it) repeated consumed characters"
        left = iter(name)
        assert next(left) == expected[0]
        right = iter(name)
        assert next(left) == expected[1] and next(right) == expected[0], "second traversal disturbed the first"
        assert list(left) == list(expected[2:]) and list(right) == list(expected[1:])
""",
    "pydicom__pydicom-1413": r"""
import io
from pydicom import DataElement, Dataset

tag = 0x00111001
for vr in ("OB", "OD", "OF", "OL", "OV", "OW", "UN"):
    ds = Dataset()
    ds.is_little_endian = True
    ds.is_implicit_VR = False
    payload = bytes([92, 0, 255, 92, 92, 17, 0, 92])
    ds.add_new(tag, vr, payload)
    element = ds[tag]
    assert element.VM == 1 and element.value == payload, (vr, "binary value split on construction")
    element.value = payload[::-1]
    assert element.VM == 1 and element.value == payload[::-1], (vr, "binary value split on reassignment")
    stream = io.BytesIO()
    ds.save_as(stream)
    assert stream.getvalue().endswith(payload[::-1]), (vr, "payload changed on write")
for text in ("A\\B", b"A\\B"):
    elem = DataElement(tag, "CS", text)
    assert elem.VM == 2 and list(elem.value) == ["A", "B"], "textual multi-values must still split"
assert DataElement(tag, "LT", "A\\B").value == "A\\B"
""",
}

REVIEWS: dict[str, str] = {
    "pydicom__pydicom-901": (
        "At @pydicom/config.py:64 the original module adds an output stream at import. Removing all handlers "
        "also drops the library's silent fallback, and removing debug(False) leaves the flag read at "
        "@pydicom/filereader.py:109 undefined. Initialize debugging=False and attach a logging.NullHandler; "
        "preserve client log levels, propagation and existing handlers. At @pydicom/config.py:113 retain "
        "the debug_on argument and add default_handler=True as an independent optional second argument. "
        "Keep a single module-owned StreamHandler for explicit debug calls. Add or remove only this handler "
        "by identity, including on repeated calls. Keep DEBUG/WARNING and debugging tied to debug_on, "
        "independent of output selection. Do not invoke the level-changing debug function on import."
    ),
    "pydicom__pydicom-1139": (
        "At @pydicom/valuerep.py:744 returning a temporary iterator over str(self) fixes membership and for "
        "loops but leaves next(name) unsupported. Initialize a per-instance character iterator in __iter__, "
        "using the decoded text from @pydicom/valuerep.py:750 so byte-backed names and separators work. "
        "Implement __next__ to advance that same iterator. A direct next before initialization should expose "
        "the missing state as AttributeError. After exhaustion preserve StopIteration until another iter call. "
        "Return the fresh character iterator from __iter__ and retain it for next(name). Returning self resets "
        "the cursor on iter(it) or list(it) and causes two independent traversals to interfere. "
        "Do not maintain a class-wide cursor, eagerly decode on construction, or change string equality."
    ),
    "pydicom__pydicom-1413": (
        "At @pydicom/dataelem.py:439 the setter interprets byte 0x5c as a multi-value separator even for "
        "opaque Other data. The earlier OL-only exception misses OD and OV. Compare the complete family of "
        "binary readers at @pydicom/values.py:804 and writers at @pydicom/filewriter.py:1154. Ensure OB, OD, "
        "OF, OL, OV, OW and UN stay intact on both construction and assignment. The existing constant at "
        "@pydicom/dataelem.py:40 also omits OV. Preserve existing ambiguous VR exceptions and keep byte-encoded "
        "text such as CS splittable. Fix this at the setter rather than trying to reassemble data when saving."
    ),
}
