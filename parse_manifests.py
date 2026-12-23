
#!/usr/bin/env python3
import re
import json
from pathlib import Path

results = []

for path in Path(".").glob("*.manifest"):
    text = path.read_text(errors="replace")

    assets = re.findall(
        r"^\s+- (Assets/.+)$", text, re.MULTILINE
    )

    dependencies = re.findall(
        r"^\s+- (.+)$",
        text.split("Dependencies:", 1)[-1],
        re.MULTILINE
    ) if "Dependencies:" in text else []

    results.append({
        "manifest": path.name,
        "assets": assets,
        "dependencies": dependencies
    })

Path("manifest_inventory.json").write_text(
    json.dumps(results, indent=2)
)

for item in results:
    print(f"\n{item['manifest']}")
    print(f"  Assets: {len(item['assets'])}")
    print(f"  Dependencies: {len(item['dependencies'])}")
