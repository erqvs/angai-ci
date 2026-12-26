"""machine.py <ci/out> <target> [<what ran>]: BUILD_MACHINE beside a Mac build: what it was built on and whether anything of it was ever started.

An Intel Mac cannot start what it makes for Apple silicon, so such a build was only compiled: its owner reads this before publishing. On a Mac of the
program's own CPU ci/build.sh says what it started, one line each in the file $CI_RAN names; without a line nothing is claimed."""
import json
import os
import platform
import subprocess
import sys

out, target = sys.argv[1:3]
said = sys.argv[3] if len(sys.argv) > 3 else ""
if not target.startswith(("mac-", "macos-")):
    sys.exit(0)
program = "arm64" if "arm64" in target else "x86_64"
machine = platform.machine()
lines = [x.strip()[:200] for x in open(said, encoding="utf-8", errors="replace") if x.strip()][:20] if said and os.path.isfile(said) else []
can = machine == program
record = {
    "target": target, "program_cpu": program, "machine_cpu": machine, "machine": os.environ.get("RUNNER_LABEL") or platform.node(),
    "system": "macOS " + platform.mac_ver()[0], "cross_compiled": not can, "started": lines if can else [],
    "note": ("started on the machine that built it: see started" if lines else "ci/build.sh does not say that it started anything") if can
            else "never started: this machine cannot run it. Try it on an Apple-silicon Mac before publishing",
}
try:
    record["cpu_name"] = subprocess.run(["sysctl", "-n", "machdep.cpu.brand_string"], capture_output=True, text=True).stdout.strip()
except OSError:
    pass
with open(os.path.join(out, "BUILD_MACHINE"), "w", encoding="utf-8", newline="\n") as f:
    f.write(json.dumps(record, indent=1) + "\n")
print(f"built on {record['machine']} ({machine}) for {program}: {record['note']}")
