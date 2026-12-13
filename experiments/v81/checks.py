"""Run each logging scenario in a fresh interpreter before importing pydicom."""

CHECKS: dict[str, str] = {
    "plain": r"""
import logging

root = logging.getLogger()
root.setLevel(logging.INFO)
from pydicom import config

logger = logging.getLogger("pydicom")
assert config.logger is logger and config.debugging is False
assert logger.level == logging.NOTSET and logger.getEffectiveLevel() == logging.INFO
assert len(logger.handlers) == 1 and isinstance(logger.handlers[0], logging.NullHandler)
silent = logger.handlers[0]
config.debug()
assert logger.level == logging.DEBUG and config.debugging is True
assert len(logger.handlers) == 2 and logger.handlers[0] is silent, "debug() must retain the silent handler"
stream = logger.handlers[1]
assert isinstance(stream, logging.StreamHandler)
for enabled, show in [(True, True), (False, True), (True, False), (False, False), (True, True)]:
    config.debug(enabled, default_handler=show)
    assert config.debugging is enabled
    assert logger.level == (logging.DEBUG if enabled else logging.WARNING)
    assert logger.handlers == ([silent, stream] if show else [silent]), "unexpected handler identity or count"
    assert root.level == logging.INFO
""",
    "client": r"""
import io
import logging
from contextlib import redirect_stderr

client_output = io.StringIO()
library_output = io.StringIO()
formatter = logging.Formatter("client:%(message)s")
client = logging.StreamHandler(client_output)
client.setFormatter(formatter)
logger = logging.getLogger("pydicom")
logger.setLevel(logging.INFO)
logger.propagate = False
logger.addHandler(client)
with redirect_stderr(library_output):
    from pydicom import config

    assert logger.level == logging.INFO and logger.propagate is False
    assert len(logger.handlers) == 2 and logger.handlers[0] is client
    silent = logger.handlers[1]
    assert isinstance(silent, logging.NullHandler)
    config.debug(False, True)
    assert logger.level == logging.WARNING and config.debugging is False
    assert len(logger.handlers) == 3 and logger.handlers[:2] == [client, silent], "client or silent handler lost"
    stream = logger.handlers[2]
    assert isinstance(stream, logging.StreamHandler) and stream is not client
    config.debug(True, True)
    assert logger.handlers == [client, silent, stream]
    logger.debug("with-default")
    config.debug(True, False)
    assert logger.handlers == [client, silent], "removing the default output must leave client handlers intact"
    logger.debug("client-only")
    config.debug(False, False)
    logger.info("filtered")
    logger.warning("warning")
    assert logger.handlers == [client, silent] and logger.propagate is False
    assert client.formatter is formatter and client.stream is client_output

assert client_output.getvalue().splitlines()[-3:] == ["client:with-default", "client:client-only", "client:warning"]
assert library_output.getvalue().count("with-default") == 1
assert "client-only" not in library_output.getvalue() and "warning" not in library_output.getvalue()
""",
}
