"""Runs one query_data call in its own process: reads the code on stdin, prints its output.

Started by sandbox.run inside a throwaway container, whose network reaches only the
catalog's data hosts. An audit hook, added after the pre-imports, also refuses to start
programs, load native libraries, import package installers or write outside the working
directory: a second wall, and the first when run outside the container.
"""

import base64
import io
import json
import os
import sys
import traceback
from contextlib import redirect_stderr, redirect_stdout

import numpy as np
import pandas as pd
import requests

namespace = {"pd": pd, "np": np, "numpy": np, "pandas": pd, "requests": requests,
             "json": json, "base64": base64, "io": io}
for name in ("pyBigWig", "pysam"):
    try:
        namespace[name] = __import__(name)
    except ImportError:
        pass

_HOME = os.path.realpath(os.getcwd())
_RUN = {"subprocess.Popen", "os.system", "os.exec", "os.posix_spawn", "os.spawn",
        "os.fork", "os.forkpty", "pty.spawn", "ctypes.dlopen"}
_CHANGE = {"os.remove", "os.rename", "os.rmdir", "os.mkdir", "os.chmod", "os.chown",
           "os.link", "os.symlink", "os.truncate", "os.utime", "shutil.rmtree", "shutil.move"}
_INSTALLERS = ("pip", "ensurepip", "setuptools", "distutils")
_WRITE_FLAGS = os.O_WRONLY | os.O_RDWR | os.O_CREAT | os.O_APPEND | os.O_TRUNC


def _inside(path) -> bool:
    if isinstance(path, int):            # an already open descriptor
        return True
    try:
        p = os.path.realpath(os.fsdecode(path))
    except (TypeError, ValueError):
        return False
    return p == _HOME or p.startswith(_HOME + os.sep)


def _guard(event, args):
    if event in _RUN:
        raise PermissionError(f"query_data cannot run programs or load libraries ({event})")
    if event == "import" and args[0].split(".")[0] in _INSTALLERS:
        raise PermissionError("query_data cannot install packages; use the tools you have")
    if event in _CHANGE and not all(_inside(a) for a in args[:2] if isinstance(a, (str, bytes, os.PathLike))):
        raise PermissionError(f"query_data cannot change files ({event})")
    if event == "open":
        path, mode, flags = (list(args) + [None, None, 0])[:3]
        writes = (isinstance(mode, str) and any(c in mode for c in "wax+")) or bool((flags or 0) & _WRITE_FLAGS)
        if writes and not _inside(path):
            raise PermissionError("query_data cannot write files")


sys.addaudithook(_guard)

code = sys.stdin.read()
out, err = io.StringIO(), io.StringIO()
try:
    with redirect_stdout(out), redirect_stderr(err):
        exec(code, namespace)
except BaseException:  # noqa: BLE001  (SystemExit included: report, do not die silently)
    err.write(traceback.format_exc())
sys.__stdout__.write(out.getvalue())
sys.__stderr__.write(err.getvalue())
