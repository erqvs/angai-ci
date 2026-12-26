"""licenses_python.py <pip-licenses json> ($ALLOW): GPL/AGPL/non-commercial packages stop the build."""
import json, os, re, sys
rows = json.load(open(sys.argv[1], encoding="utf-8"))
norm = lambda n: re.sub(r"[-_.]+", "-", n.strip().lower())
allowed = {norm(x) for x in os.environ.get("ALLOW", "").split(",") if x.strip()}
granted = re.compile(r"^PolyForm-Noncommercial(-1\.0\.0)? AND MIT$")
bad = re.compile(r"(?i)(^|[^A-Za-z])A?GPL|PolyForm[- ]?Noncommercial|CC-BY-NC|Commons[- ]Clause")
weak = re.compile(r"(?i)LGPL|MPL|EPL|CDDL")
hit, notable = [], []
for r in rows:
    name, lic = r.get("Name") or r.get("name"), str(r.get("License") or r.get("license") or "UNKNOWN")
    if bad.search(lic) and norm(name) in allowed and granted.match(lic.strip()): notable.append(f"{name} ({lic}) -- allowed by the dispatch's grant list")
    elif bad.search(lic): hit.append(f"{name} ({lic})")
    elif weak.search(lic) or lic.upper().startswith("UNKNOWN"): notable.append(f"{name} ({lic})")
print(f"{len(rows)} Python packages; {len(notable)} weak-copyleft or unknown:")
for n in notable: print("  ", n)
if hit:
    print("::error::GPL/AGPL/non-commercial dependencies: " + "; ".join(hit)); sys.exit(1)
