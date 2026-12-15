import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import frappe_rest as fr  # noqa: E402

so = fr.get_doc("Sales Order", "KG2627070268")
print("SO:", so.get("name"))
print("Customer:", so.get("customer"))
print("Items:")
for i, item in enumerate(so.get("items") or []):
    print(f"  [{i}] item_code={item.get('item_code')} item_name={item.get('item_name')} description={item.get('description')} qty={item.get('qty')}")
