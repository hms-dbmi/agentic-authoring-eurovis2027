"""query_data in Docker: a throwaway container per call, with no project files, no keys and a
read-only filesystem, whose only network is a proxy that connects to the catalog's data hosts.
Builds the images and starts the proxy on first use; Docker must be running."""

import fcntl
import glob
import hashlib
import os
import re
import subprocess
import tempfile
import uuid

from config import DATASETS_DIR

_DIR = os.path.dirname(os.path.abspath(__file__))
IMAGE = "gosling-query-data:1"
PROXY_IMAGE = "gosling-query-proxy:1"
PROXY = "gosling-query-proxy"
NET = "gosling-query-net"            # internal: no route out except through the proxy
_ready = False


def _docker(*args: str, check: bool = True) -> subprocess.CompletedProcess:
    return subprocess.run(["docker", *args], capture_output=True, text=True, check=check)


def data_hosts() -> list[str]:
    """Every host a catalog's `url` or `indexUrl` points at, in any dataset version."""
    hosts = set()
    for f in glob.glob(os.path.join(DATASETS_DIR, "*", "data_catalog_*.json")):
        with open(f) as fh:
            hosts.update(re.findall(r'"(?:url|indexUrl)"\s*:\s*"https?://([^/":]+)', fh.read()))
    return sorted(hosts)


def _ensure() -> None:
    """Build what is missing and (re)start the proxy when the catalog's hosts changed."""
    global _ready
    if _ready:
        return
    with open(os.path.join(tempfile.gettempdir(), "gosling-query-sandbox.lock"), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)      # parallel workers start it once
        for image, dockerfile in ((IMAGE, "sandbox.Dockerfile"), (PROXY_IMAGE, "proxy.Dockerfile")):
            if _docker("image", "inspect", image, check=False).returncode:
                _docker("build", "-t", image, "-f", os.path.join(_DIR, dockerfile), _DIR)
        hosts = " ".join(f"^{re.escape(h)}(:[0-9]+)?$" for h in data_hosts())
        tag = hashlib.sha1(hosts.encode()).hexdigest()[:12]
        state = _docker("inspect", "-f", '{{.State.Running}} {{index .Config.Labels "hosts"}}',
                        PROXY, check=False).stdout.split()
        if state != ["true", tag]:
            _docker("rm", "-f", PROXY, check=False)
            _docker("network", "create", "--internal", NET, check=False)
            _docker("run", "-d", "--rm", "--name", PROXY, "--label", f"hosts={tag}",
                    "-e", f"HOSTS={hosts}", PROXY_IMAGE)
            _docker("network", "connect", NET, PROXY)
    _ready = True


def run(code: str, timeout: int) -> subprocess.CompletedProcess:
    """Run query_runner.py on `code` in a fresh container. Raises TimeoutExpired after
    `timeout` seconds of work (plus a few for the container to start)."""
    _ensure()
    name = f"gosling-query-{uuid.uuid4().hex[:12]}"
    proxy = f"http://{PROXY}:8888"
    cmd = ["docker", "run", "--rm", "-i", "--name", name, "--network", NET,
           # both cases: requests reads either, libcurl (pysam, pyBigWig) the lowercase one
           "-e", f"HTTPS_PROXY={proxy}", "-e", f"https_proxy={proxy}",
           "-e", f"HTTP_PROXY={proxy}", "-e", f"http_proxy={proxy}",
           "--read-only", "--tmpfs", "/tmp:rw,size=512m,mode=1777", "--workdir", "/tmp",
           "--user", "65534:65534", "--cap-drop", "ALL", "--security-opt", "no-new-privileges",
           "--memory", "2g", "--cpus", "2", "--pids-limit", "64",
           IMAGE, "python", "-I", "/runner/query_runner.py"]
    try:
        return subprocess.run(cmd, input=code, capture_output=True, text=True, timeout=timeout + 5)
    except subprocess.TimeoutExpired:
        _docker("rm", "-f", name, check=False)   # stopping the client leaves the container
        raise


if __name__ == "__main__":
    print("\n".join(data_hosts()))
