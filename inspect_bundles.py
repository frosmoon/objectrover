
import UnityPy
import hashlib
import json
from pathlib import Path

for filename in ("presents", "intrinsicshop"):
    path = Path(filename)

    if not path.exists():
        continue

    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    env = UnityPy.load(str(path))

    print(f"\n{'=' * 65}")
    print(f"BUNDLE: {filename}")
    print(f"SIZE:   {path.stat().st_size:,} bytes")
    print(f"SHA256: {digest}")
    print(f"OBJECTS: {len(env.objects)}")
    print("=" * 65)

    inventory = []

    for obj in env.objects:
        try:
            data = obj.read()
            item = {
                "path_id": obj.path_id,
                "type": obj.type.name,
                "name": getattr(data, "m_Name", "")
            }
            inventory.append(item)

            print(
                f"{item['type']:25} "
                f"{item['path_id']:12} "
                f"{item['name']}"
            )

        except Exception as exc:
            print(f"ERROR: {obj.path_id}: {exc}")

    Path(f"{filename}_inventory.json").write_text(
        json.dumps(inventory, indent=2)
    )
