"""cpu.py <target> (in ci/out; $PYAPP): every executable there, archives included, is for the target's CPU."""
import io, os, struct, sys, tarfile
target = sys.argv[1]
want = {"linux-x64": ("elf", 62), "win-x64": ("pe", 0x8664), "windows-x64": ("pe", 0x8664),
        "mac-arm64": ("macho", 0x0100000c), "macos-arm64": ("macho", 0x0100000c),
        "mac-x64": ("macho", 0x01000007), "macos-x64": ("macho", 0x01000007),
        "mac-arm64-native": ("macho", 0x0100000c), "macos-arm64-native": ("macho", 0x0100000c)}[target]
names = {("elf", 62): "ELF x86_64", ("pe", 0x8664): "PE x86_64 (AMD64)", ("macho", 0x0100000c): "Mach-O arm64", ("macho", 0x01000007): "Mach-O x86_64"}
def kind(b):
    """(format, [cpu...]) of an executable's first bytes, or None for anything else"""
    if b[:4] == b"\x7fELF" and len(b) > 20:
        return "elf", [struct.unpack_from("<H", b, 18)[0]]
    if b[:2] == b"MZ" and len(b) > 0x40:
        o = struct.unpack_from("<I", b, 0x3c)[0]
        if o + 6 <= len(b) and b[o:o+4] == b"PE\0\0":
            return "pe", [struct.unpack_from("<H", b, o + 4)[0]]
        return None
    if b[:4] in (b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe"):
        return "macho", [struct.unpack_from("<I", b, 4)[0]]
    if b[:4] == b"\xca\xfe\xba\xbe" and len(b) > 8:
        n = struct.unpack_from(">I", b, 4)[0]
        if 1 <= n <= 4 and len(b) >= 8 + 20 * n:
            cpus = [struct.unpack_from(">I", b, 8 + 20 * i)[0] for i in range(n)]
            if all(c in (0x01000007, 0x0100000c, 7, 12) for c in cpus):
                return "macho", cpus
    return None
checked, bad = 0, []
def managed(b):
    """a .NET assembly (CLR header present): its machine field says i386 for AnyCPU code, so it is not native code of that CPU"""
    o = struct.unpack_from("<I", b, 0x3c)[0]
    magic = struct.unpack_from("<H", b, o + 24)[0]
    at = o + 24 + (96 if magic == 0x10b else 112) + 14 * 8
    return at + 8 <= len(b) and struct.unpack_from("<II", b, at)[1] != 0
def look(label, head):
    global checked
    k = kind(head)
    if k is None:
        return
    checked += 1
    fmt, cpus = k
    if fmt == "pe" and os.environ.get("PYAPP") == "true" and cpus != [want[1]]:
        parts = label.replace("\\", "/").lower().split("/")
        # a Python app's packages carry .NET assemblies (pythonnet, pywebview) and a native helper per other CPU in an x86/ or arm64/
        # folder: neither runs as this target's code. The app's own executables and every other native file keep the rule.
        if managed(head) or ("site-packages" in parts and ("x86" in parts or "arm64" in parts)):
            return
    if fmt != want[0] or want[1] not in cpus or (len(cpus) != 1 and os.environ.get("PYAPP") != "true"):
        bad.append(f"{label}: {fmt} cpu {[hex(c) for c in cpus]}, wanted {names[want]}")
for root, _, files in os.walk("."):
    for f in files:
        path = os.path.join(root, f)
        if f.endswith((".tar.gz", ".tgz")):
            with tarfile.open(path) as t:
                for m in t:
                    if m.isfile() and m.size > 64:
                        look(f"{path}:{m.name}", t.extractfile(m).read(4096))
        elif not f.endswith((".zip", ".json", ".md", ".txt", ".sha256", ".lock")) and f not in ("SHA256SUMS", "NOTICE", "SOURCE_COMMIT", "BUILD_COMMIT", "UPSTREAM_COMMIT"):
            with open(path, "rb") as fh:
                look(path, fh.read(4096))
print(f"{checked} executable(s) checked for {target} ({names[want]})")
if "--require-native" in sys.argv[2:] and not checked:
    sys.exit("no native executable for " + target)
if bad:
    print("::error::wrong CPU for " + target + ": " + "; ".join(bad)); sys.exit(1)
