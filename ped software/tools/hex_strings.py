import re
from pathlib import Path


def decode_intel_hex(path: Path) -> bytes:
    memory: dict[int, bytes] = {}
    extended = 0
    for line in path.read_text(encoding="utf-8", errors="ignore").splitlines():
        if not line.startswith(":"):
            continue
        count = int(line[1:3], 16)
        address = int(line[3:7], 16)
        record_type = int(line[7:9], 16)
        data = bytes.fromhex(line[9 : 9 + count * 2])
        if record_type == 4:
            extended = int.from_bytes(data, "big") << 16
        elif record_type == 0:
            memory[extended + address] = data
    return b"".join(memory[key] for key in sorted(memory))


def main() -> None:
    for path in (
        Path(r"c:\Users\skytycoon\Desktop\v1.0.hex"),
        Path(r"c:\Users\skytycoon\Neuer Ordner\firmware-ecam\PED-ECAM-SW.hex"),
    ):
        if not path.exists():
            print(f"MISSING {path}")
            continue
        blob = decode_intel_hex(path)
        strings = [
            item.decode("ascii", errors="ignore")
            for item in re.findall(rb"[\x20-\x7e]{4,}", blob)
        ]
        print(f"=== {path.name} ({len(strings)} strings) ===")
        for value in strings:
            if any(
                token in value
                for token in ("ECAM", "POT", "IN1", "MAQ", "ready", "panel", "PED")
            ):
                print(value)


if __name__ == "__main__":
    main()
