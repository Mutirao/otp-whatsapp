"""Ajusta o config.toml do Supabase local do T2b (login por celular + gancho SMS)."""
import re
import sys
from pathlib import Path

p = Path(sys.argv[1])
t = p.read_text()

def troca(antes: str, depois: str, n: int = 1) -> None:
    global t
    if antes not in t:
        raise SystemExit(f"não achei: {antes!r}")
    t = t.replace(antes, depois, n)

troca('project_id = "supa"', 'project_id = "t2b-supa"')
for velho, novo in [(54321, 54831), (54322, 54832), (54320, 54830), (54329, 54839), (54323, 54833),
                    (54324, 54834), (54327, 54837), (8083, 8093)]:
    t = re.sub(rf"\b{velho}\b", str(novo), t)

troca('site_url = "http://127.0.0.1:3000"', 'site_url = "http://localhost:4331"')
t = re.sub(r'^additional_redirect_urls = .*$', 'additional_redirect_urls = ["http://localhost:4331/entrar"]', t, flags=re.M)
t = re.sub(r'^# signing_keys_path = .*$', 'signing_keys_path = "./signing_keys.json"', t, flags=re.M)
if 'signing_keys_path = "./signing_keys.json"' not in t:
    raise SystemExit("signing_keys_path não ficou")

# [auth.sms]: cadastro e entrada por celular, com confirmação por código.
# O limite do Auth é global (todos os números): 30/h acaba no meio de duas rodadas do e2e.
troca('sms_sent = 30\n', 'sms_sent = 300\n')
troca('[auth.sms]\n# Allow/disallow new user signups via SMS to your project.\nenable_signup = false',
      '[auth.sms]\n# Allow/disallow new user signups via SMS to your project.\nenable_signup = true')
troca('# If enabled, users need to confirm their phone number before signing in.\nenable_confirmations = false',
      '# If enabled, users need to confirm their phone number before signing in.\nenable_confirmations = true')
troca('template = "Your code is {{ .Code }}"\n# Controls the minimum amount of time that must pass before sending another sms otp.\nmax_frequency = "5s"',
      'template = "Seu código: {{ .Code }}"\n# Controls the minimum amount of time that must pass before sending another sms otp.\nmax_frequency = "2s"')

# CAPTCHA nativo do Auth (Turnstile), com a secreta de TESTE que sempre passa.
troca('# [auth.captcha]\n# enabled = true\n# provider = "hcaptcha"\n# secret = ""\n',
      '[auth.captcha]\nenabled = true\nprovider = "turnstile"\n# Chaves de TESTE do Cloudflare: 1x...AA sempre passa; 2x...AA sempre falha.\nsecret = "1x0000000000000000000000000000000AA"\n')

# Gancho Send SMS apontando para a ponte local (porta 8090 do host).
troca('# This hook runs before a new user is created',
      '[auth.hook.send_sms]\nenabled = true\nuri = "http://localhost:8090/gancho/send-sms"\n'
      'secrets = "env(T2B_HOOK_SECRET)"\n\n# This hook runs before a new user is created')

# OAuth server (o Dex é cliente dele), com o consentimento do site.
i = t.index('[auth.oauth_server]')
bloco = t[i:].split('\n\n', 1)[0]
novo = re.sub(r'^#?\s*enabled = \w+', 'enabled = true', bloco, count=1, flags=re.M)
novo = re.sub(r'^#?\s*authorization_url_path = .*$', 'authorization_url_path = "/entrar/consentir"', novo, flags=re.M)
t = t.replace(bloco, novo)
p.write_text(t)
print("ok")
