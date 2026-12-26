"""glibc.py <highest version> (in ci/out): no Linux program there asks for a newer glibc than the machines it is given to have. Exit 3 when one does."""
import os
import re
import sys
import tarfile

most = tuple(int(x) for x in sys.argv[1].split("."))
bad = []


def look(name, data):
    if data[:4] != b"\x7fELF":
        return
    need = max((tuple(int(x) for x in m.split(b".")) for m in re.findall(rb"\0GLIBC_(\d+\.\d+)(?:\.\d+)?(?=\0)", data)), default=(0,))
    if need > most:
        bad.append(f"{name} needs glibc {'.'.join(map(str, need))}")


for root, _, files in os.walk("."):
    for f in files:
        path = os.path.join(root, f)
        if f.endswith((".tar.gz", ".tgz")):
            with tarfile.open(path) as t:
                for m in t:
                    if m.isfile():
                        look(f"{path}:{m.name}", t.extractfile(m).read())
        else:
            with open(path, "rb") as h:
                if h.read(4) == b"\x7fELF":
                    h.seek(0)
                    look(path, h.read())
if bad:
    print(f"newer than glibc {sys.argv[1]}: " + "; ".join(bad))
    sys.exit(3)
