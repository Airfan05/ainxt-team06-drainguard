import re
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from backend.flow_profile import classify_flow

CONSTANTS = ("FLOW_HEALTHY_MIN", "FLOW_MINOR_MIN", "FLOW_MAJOR_MIN")
SKETCH = REPO_ROOT / "firmware" / "uno" / "drainguard_uno.ino"


def firmware_thresholds(path):
    if not path.is_file():
        return None
    text = path.read_text(encoding="utf-8")
    values = {}
    for name in CONSTANTS:
        match = re.search(rf"const\s+float\s+{name}\s*=\s*([0-9.]+)\s*;", text)
        if match:
            values[name] = float(match.group(1))
    return values


def backend_thresholds():
    first = {}
    for tick in range(0, 1001):
        value = round(tick / 10, 1)
        status = classify_flow(value)
        if status not in first:
            first[status] = value
    return {
        "FLOW_HEALTHY_MIN": first["healthy"],
        "FLOW_MINOR_MIN": first["minor"],
        "FLOW_MAJOR_MIN": first["major"],
    }


def main():
    firmware = firmware_thresholds(SKETCH)
    if firmware is None:
        print(f"MISSING: firmware sketch not found: {SKETCH}")
        return 1
    absent = [name for name in CONSTANTS if name not in firmware]
    if absent:
        print(f"MISSING: constants not declared in {SKETCH}:")
        for name in absent:
            print(f"  {name}")
        return 1
    backend = backend_thresholds()
    drift = {
        name: (firmware[name], backend[name])
        for name in CONSTANTS
        if firmware[name] != backend[name]
    }
    if drift:
        print("MISMATCH: firmware thresholds drifted from backend classify_flow:")
        for name, (firmware_value, backend_value) in drift.items():
            print(f"  {name}: firmware={firmware_value} backend={backend_value}")
        return 1
    print("MATCH: " + ", ".join(f"{name}={backend[name]}" for name in CONSTANTS))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
