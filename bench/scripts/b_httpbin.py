"""Optional loopback-only compatibility fixture for legacy tests that honor HTTPBIN_URL."""

import hashlib
import io
import subprocess
import tarfile
from pathlib import Path

URL = "http://httpbin.org/"


def fingerprint(folder: Path) -> str:
    wheels = sorted(folder.glob("*.whl"))
    if not wheels or not any(p.name.startswith("httpbin-0.10.2-") for p in wheels):
        raise ValueError("Expected pinned httpbin wheels")
    return hashlib.sha256(
        "".join(p.name + hashlib.sha256(p.read_bytes()).hexdigest() for p in wheels).encode()
    ).hexdigest()


def local_httpbin(env, folder: Path) -> None:
    from b_runtime import pipe

    stream = io.BytesIO()
    with tarfile.open(mode="w", fileobj=stream) as archive:
        for file in sorted(folder.glob("*.whl")):
            if file.is_symlink() or not file.is_file():
                raise ValueError("Unexpected fixture type")
            archive.add(file, arcname=file.name)
    cmd = """set -eu
cd /tmp
mkdir -p http-wheels
tar -xf - -C http-wheels
python -m pip install -q --disable-pip-version-check --no-index --no-deps --target /tmp/http-lib /tmp/http-wheels/*.whl
"""
    out = pipe(env, ["bash", "-c", cmd], stream.getvalue())
    if out["returncode"]:
        raise RuntimeError(out["output"][-600:])
    server = (
        "PYTHONPATH=/tmp/http-lib python -B -m gunicorn --bind 127.0.0.1:80 "
        "--workers 1 --threads 4 --keep-alive 5 httpbin:app >/tmp/http.log 2>&1"
    )
    subprocess.run(
        [
            "docker",
            "exec",
            "-d",
            "-e",
            "BASH_ENV=/root/.bashrc",
            "-w",
            "/tmp",
            env.container_id,
            "bash",
            "-c",
            server,
        ],
        check=True,
        timeout=25,
    )
    health = """import time,urllib.request
for i in range(35):
    try:
        with urllib.request.urlopen('http://httpbin.org/get',timeout=1) as r:
            if r.status==200:
                break
    except OSError:
        time.sleep(0.25)
else:
    from pathlib import Path
    raise RuntimeError(Path('/tmp/http.log').read_text()[-900:])
"""
    result = pipe(env, ["bash", "-c", "cd /tmp; python -B -"], health.encode())
    if result["returncode"]:
        raise RuntimeError(result["output"][-1100:])
    env.config.env["HTTPBIN_URL"] = URL
