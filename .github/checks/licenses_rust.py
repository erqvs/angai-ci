"""licenses_rust.py <cargo metadata> <list to write>: the third-party crates and their licences; a GPL/AGPL one stops the build."""
import json, re, sys
meta = json.load(open(sys.argv[1], encoding="utf-8"))
ok = re.compile(r"^(MIT|Apache-2\.0|BSD-[23]-Clause|ISC|Zlib|Unicode-3\.0|Unicode-DFS-2016|CC0-1\.0|0BSD|BSL-1\.0|MIT-0|Unlicense|OpenSSL|NCSA)$")
weak = re.compile(r"^(MPL-2\.0|LGPL-.*|EPL-.*|CDDL-.*)$")
strong = re.compile(r"^(A?GPL-.*)$")
rows, bad, notable = [], [], []
for p in meta["packages"]:
    if p.get("source") is None:      # the workspace's own crates
        continue
    lic = (p.get("license") or "UNKNOWN").replace("/", " OR ")
    # an OR expression is satisfied by its best alternative; an AND one needs every part
    alts = [[t.strip("() ") for t in a.split(" AND ")] for a in re.split(r"\s+OR\s+", lic)]
    def rank(t):
        return 0 if ok.match(t) else 1 if weak.match(t) else 3 if strong.match(t) else 2
    best = min(max(rank(t) for t in a) for a in alts)
    rows.append({"name": p["name"], "version": p["version"], "license": p.get("license") or "UNKNOWN", "rank": best})
    if best == 3: bad.append(f'{p["name"]} {p["version"]} ({lic})')
    elif best >= 1: notable.append(f'{p["name"]} {p["version"]} ({lic})')
json.dump(sorted(rows, key=lambda r: r["name"]), open(sys.argv[2], "w", encoding="utf-8"), ensure_ascii=False, indent=1)
print(f"{len(rows)} third-party crates; {len(notable)} not plainly MIT/Apache-style:")
for n in notable: print("  ", n)
if bad:
    print("::error::GPL/AGPL dependencies: " + "; ".join(bad)); sys.exit(1)
