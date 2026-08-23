from pathlib import Path

p = Path(r"C:\Users\skytycoon\Desktop\ped software\bridge_run.log")
out = Path(r"C:\Users\skytycoon\Desktop\test rasperry\_ohp_log_scan.txt")
lines = p.read_text(encoding="utf-8", errors="replace").splitlines()
keep = []
for l in lines:
    if not any(t in l for t in ("10:19:", "10:20:", "10:21:", "10:22:")):
        continue
    if any(
        x in l
        for x in (
            "ISR=",
            "HW <<<",
            "[OHP]",
            "Man VS",
            "Smok",
            "Emer",
            "Seatbelt",
            "IDENT",
            "fw",
        )
    ):
        keep.append(l.replace("\u2192", "->"))
out.write_text("\n".join(keep), encoding="utf-8")
print(f"wrote {len(keep)} lines")
