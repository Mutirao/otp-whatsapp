"""Grava API_URL, ANON_KEY e SERVICE_ROLE_KEY do Supabase local em keys.json (600), sem imprimir."""
import json
import os
import subprocess
from pathlib import Path

aqui = Path(os.environ.get("T2B_DIR", "/home/lucas/.hermes/cache/scratch/t2b"))
out = subprocess.run(
    ["/mnt/data/code/soberania-digital/crm/node_modules/.bin/supabase", "status", "-o", "json"],
    cwd=aqui / "supa", capture_output=True, text=True, check=True,
).stdout
d = json.loads(out[out.index("{"): out.rindex("}") + 1])
k = {"API_URL": d["API_URL"], "ANON_KEY": d["ANON_KEY"], "SERVICE_ROLE_KEY": d["SERVICE_ROLE_KEY"]}
p = aqui / "keys.json"
fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
with os.fdopen(fd, "w") as f:
    json.dump(k, f)
print("API_URL", k["API_URL"], "chaves gravadas")

env = subprocess.run(["docker", "inspect", "supabase_auth_t2b-supa", "--format", "{{range .Config.Env}}{{println .}}{{end}}"],
                     capture_output=True, text=True, check=True).stdout.splitlines()
mostrar = ("GOTRUE_EXTERNAL_PHONE_ENABLED", "GOTRUE_SMS_AUTOCONFIRM", "GOTRUE_HOOK_SEND_SMS_ENABLED",
           "GOTRUE_HOOK_SEND_SMS_URI", "GOTRUE_SMS_OTP_EXP", "GOTRUE_SMS_OTP_LENGTH", "GOTRUE_SMS_MAX_FREQUENCY",
           "GOTRUE_OAUTH_SERVER_ENABLED", "GOTRUE_OAUTH_SERVER_AUTHORIZATION_PATH", "GOTRUE_SMS_PROVIDER",
           "GOTRUE_RATE_LIMIT_SMS_SENT", "GOTRUE_SITE_URL", "GOTRUE_MAILER_AUTOCONFIRM")
for linha in env:
    nome = linha.split("=", 1)[0]
    if nome in mostrar:
        print(linha)
    elif nome == "GOTRUE_HOOK_SEND_SMS_SECRETS":
        print(nome, "= (definido)" if linha.split("=", 1)[1] else "= VAZIO")
