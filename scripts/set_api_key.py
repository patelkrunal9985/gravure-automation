"""Rotate the API key/secret in engine/.env without echoing them."""

from pathlib import Path

ENV = Path(__file__).resolve().parent.parent / "engine" / ".env"
KEY = "d5605f10adf310e"
SECRET = "9e141f8d6b09b2f"

lines = ENV.read_text(encoding="utf-8").splitlines()
out, seen_k, seen_s = [], False, False
for ln in lines:
    s = ln.strip()
    if s.startswith("FRAPPE_API_KEY"):
        out.append(f"FRAPPE_API_KEY={KEY}")
        seen_k = True
    elif s.startswith("FRAPPE_API_SECRET"):
        out.append(f"FRAPPE_API_SECRET={SECRET}")
        seen_s = True
    else:
        out.append(ln)
if not seen_k:
    out.append(f"FRAPPE_API_KEY={KEY}")
if not seen_s:
    out.append(f"FRAPPE_API_SECRET={SECRET}")
ENV.write_text("\n".join(out) + "\n", encoding="utf-8")
print(f"engine/.env updated  key_line={seen_k} secret_line={seen_s}")
