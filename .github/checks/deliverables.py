"""deliverables.py <ci/out> <commit> <archive>: an encrypted build's result is what its SHA256SUMS.txt lists, plain files only; one tar.gz of it."""
import hashlib, os, sys, tarfile
out, ref, dest = sys.argv[1:4]
sums = os.path.join(out, "SHA256SUMS.txt")
if os.path.islink(sums): sys.exit("link")
listed = {}
provided = os.path.lexists(sums)
if provided:
    for line in open(sums, encoding="utf-8").read().splitlines():
        if not line.strip(): continue
        digest, name = line.split(None, 1)
        name = name.lstrip("*").strip()
        parts = name.replace("\\", "/").split("/")
        if len(digest) != 64 or name.startswith(("/", "\\")) or ".." in parts or ":" in name: sys.exit("bad entry")
        listed[name] = digest.lower()
    if not listed: sys.exit("empty list")
extra = {n for n in ("THIRD-PARTY-LICENSES.json",) if os.path.isfile(os.path.join(out, n))}      # the license step's own output; everything else the build leaves must be listed
if os.path.isfile(os.path.join(out, "BUILD_MACHINE")): extra.add("BUILD_MACHINE")      # machine.py's, of a Mac build
present = set()
for root, dirs, files in os.walk(out):
    for d in dirs:
        if os.path.islink(os.path.join(root, d)): sys.exit("link")
    for f in files:
        path = os.path.join(root, f)
        if os.path.islink(path) or not os.path.isfile(path): sys.exit("not a regular file")
        present.add(os.path.relpath(path, out).replace(os.sep, "/"))
present.discard("SHA256SUMS.txt")
if provided:
    if present - set(listed) - extra: sys.exit("unlisted file")
    if set(listed) - present: sys.exit("missing file")
present.discard("BUILD_COMMIT")
if not present: sys.exit("empty list")
# Attach only the runner's private report after validating the plugin's own file list.
for report, name in zip(sys.argv[4:], ("BUILD_CACHE.json", "BUILD_CARGO.json")):
    if os.path.isfile(report) and not os.path.islink(report) and name not in present and os.path.getsize(report) <= 1024:
        with open(report, "rb") as src, open(os.path.join(out, name), "xb") as dst:
            dst.write(src.read(1024))
        present.add(name)


class HashReader:
    """Hash the same bytes tarfile consumes, including on outputs with no supplied list."""
    def __init__(self, stream):
        self.stream = stream
        self.hash = hashlib.sha256()

    def read(self, size):
        chunk = self.stream.read(size)
        self.hash.update(chunk)
        return chunk


# Keep the existing gzip envelope, but store already compressed packages without deflating them again.
packed = (".zip", ".gz", ".xz", ".zst", ".7z", ".bz2")
raw = sum(os.stat(os.path.join(out, n)).st_size for n in present if not n.lower().endswith(packed))
level = 0 if raw < 1024 * 1024 and any(n.lower().endswith(packed) for n in present) else 6
lines = []
with tarfile.open(dest, "w:gz", compresslevel=level, dereference=True, copybufsize=1 << 20) as tar:
    for name in sorted(present) + ["BUILD_COMMIT", "SHA256SUMS.txt"]:
        path = os.path.join(out, name)
        if name == "BUILD_COMMIT" or name == "SHA256SUMS.txt":
            if os.path.lexists(path): os.unlink(path)  # never truncate a hard-linked payload
            with open(path, "x", encoding="utf-8", newline="\n") as fh:
                fh.write(ref + "\n" if name == "BUILD_COMMIT" else "".join(lines))
        with open(path, "rb") as fh:
            info = tar.gettarinfo(fileobj=fh, arcname=name)
            if not info or not info.isfile(): sys.exit("not a regular file")
            info.uid = info.gid = 0; info.uname = info.gname = ""; info.mtime = 0
            info.mode = 0o755 if info.mode & 0o111 else 0o644
            reader = HashReader(fh)
            tar.addfile(info, reader)
            digest = reader.hash.hexdigest()
        if name in listed and name not in extra and listed[name] != digest: sys.exit("digest mismatch")
        lines.append(f"{digest}  {name}\n")
