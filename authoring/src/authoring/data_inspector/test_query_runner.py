"""query_data's container and process guard (Docker must be running).
Run: python src/authoring/data_inspector/test_query_runner.py"""

import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", ".."))
from data_inspector.inspector import query_dataset  # noqa: E402

CASES = [
    ("reads with pandas", "print(pd.DataFrame({'a': [1, 2]})['a'].sum())", "3", True),
    ("writes in its own folder", "open('x.txt', 'w').write('ok'); print(open('x.txt').read())", "ok", True),
    ("no pip import", "import pip", "cannot install packages", False),
    ("no subprocess", "import subprocess; subprocess.run(['echo', 'hi'])", "cannot run programs", False),
    ("no os.system", "import os; os.system('echo hi')", "cannot run programs", False),
    ("no writes outside", f"open({os.path.expanduser('~/query_data_probe.txt')!r}, 'w')", "cannot write files", False),
    ("no deleting outside", f"import os; os.remove({__file__!r})", "cannot change files", False),
    ("no secrets in env", "import os, re; print(sorted(k for k in os.environ"
     " if re.search('API|TOKEN|SECRET|PASSWORD', k.upper())))", "[]", True),
    ("no project files", f"import os; print(os.path.exists({__file__!r}))", "False", True),
    ("pip is not installed", "import importlib.util as u; print(u.find_spec('pip'))", "None", True),
    ("reaches a data host", "print(requests.get('https://server.gosling-lang.org/api/v1/tileset_info/"
     "?d=gene-annotation', timeout=20).status_code)", "200", True),
    ("reads a remote BAM (htslib through the proxy)",
     "b = pysam.AlignmentFile('https://s3.amazonaws.com/gosling-lang.org/data/example_higlass.bam');"
     " print(sum(1 for _ in b.fetch('chr1', 205000, 205100)) > 0)", "True", True),
    ("no other hosts","requests.get('https://pypi.org/simple/', timeout=20)", "ProxyError", False),
    ("no way around the proxy: no name lookup",
     "import socket; socket.create_connection(('pypi.org', 443), timeout=10)", "gaierror", False),
    ("no way around the proxy: no route", "import socket; socket.create_connection(('1.1.1.1', 443), timeout=10)",
     "OSError", False),
]


def main() -> int:
    fails = 0
    for name, code, want, ok in CASES:
        out = query_dataset(code, timeout=60)
        good = want in out and (("Traceback" in out) != ok)
        print(("ok    " if good else "FAIL  ") + name + ("" if good else f"\n      {out[-300:]}"))
        fails += not good
    out = query_dataset("import time; time.sleep(30)", timeout=2)
    good = "Stopped after 2 s" in out
    print(("ok    " if good else "FAIL  ") + "timeout kills it" + ("" if good else f"\n      {out}"))
    fails += not good
    assert os.path.exists(__file__), "the guard let the test file be deleted"
    return 1 if fails else 0


if __name__ == "__main__":
    sys.exit(main())
