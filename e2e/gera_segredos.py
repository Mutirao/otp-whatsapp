"""Gera os segredos locais do T2b em segredos.env (modo 600), sem imprimir."""
import base64
import os
import secrets
from pathlib import Path

p = Path(os.environ.get("T2B_DIR", "/home/lucas/.hermes/cache/scratch/t2b")) / "segredos.env"
if p.exists():
    print("já existe")
else:
    linhas = [
        f"T2B_HOOK_SECRET=v1,whsec_{base64.b64encode(secrets.token_bytes(32)).decode()}",
        f"T2B_EVOLUTION_APIKEY={secrets.token_urlsafe(24)}",
    ]
    fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    with os.fdopen(fd, "w") as f:
        f.write("\n".join(linhas) + "\n")
    print("criado", oct(p.stat().st_mode & 0o777))
