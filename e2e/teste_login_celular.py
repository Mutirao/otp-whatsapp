"""E2E local do T2b: login da Conta da Rede por celular + código no WhatsApp.

Cadeia testada (tudo local, nada de produção):
  navegador -> Dex v2.46.1 (defaultMFAChain: []) -> Supabase Auth v2.197 (OAuth server)
  -> site /entrar (branch login-celular) -> /otp -> gancho Send SMS -> ponte otp-whatsapp
  -> mock da Evolution (o teste lê o código daqui) -> /verify -> /entrar/usuario
  -> e-mail-identificador gravado -> consentimento automático do cliente dex -> Dex -> app.

Casos:
  1. cadastro novo: celular fictício, código do mock, nome, sugestão de usuário, e-mail
     gravado já confirmado e sem e-mail enviado, sessão; o Dex entrega o token sem TOTP
     e com email=<usuario>@soberania.digital;
  2. código errado recusado;
  3. segundo login do mesmo celular: não pede usuário, mesmo sub no Dex;
  4. usuário reservado, já usado e mal formado são recusados (segunda conta);
  5. mudar o usuário: o id_token do OAuth server (cliente direto, tipo dex) e o do Dex
     (num login novo) trazem o e-mail novo e o mesmo sub. INFO: uma sessão do Dex aberta
     antes da troca continua com o e-mail antigo até acabar;
  6. o código nunca aparece no log da ponte; o telefone aparece mascarado.
  7. CAPTCHA nativo do Auth (Turnstile, chaves de TESTE do Cloudflare): sem token o
     Auth recusa; com a secreta que sempre falha (2x...AA), o Auth recusa, a tela avisa
     e nenhum código sai. O teste volta à secreta que passa (1x...AA).

Pré-requisitos: Supabase local (T2B_DIR/supa), ponte e mock no ar (sobe_ponte.sh),
worktree do site com `npm ci`. O teste sobe e derruba o `astro dev` (porta 4331) e o
container t2b-dex (rede do host, porta 5570).

  T2B_DIR=... SITE_DIR=... uv run -q --with playwright --with httpx python teste_login_celular.py
"""

from __future__ import annotations

import base64
import hashlib
import http.server
import json
import os
import random
import re
import secrets
import shutil
import string
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlparse

import httpx
from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).parent))
import auth_local  # noqa: E402

T2B_DIR = Path(os.environ.get("T2B_DIR", "/home/lucas/.hermes/cache/scratch/t2b"))
SITE_DIR = Path(
    os.environ.get(
        "SITE_DIR", "/mnt/data/code/soberania-digital/website-soberania-digital/.worktrees/login-celular"
    )
)
K = json.loads((T2B_DIR / "keys.json").read_text())
API = K["API_URL"]
AUTH = API + "/auth/v1"
ANON = {"apikey": K["ANON_KEY"]}
ADM = {"apikey": K["SERVICE_ROLE_KEY"], "Authorization": "Bearer " + K["SERVICE_ROLE_KEY"]}
MOCK = "http://127.0.0.1:8091"
TURNSTILE_PASSA = "1x0000000000000000000000000000000AA"
TURNSTILE_FALHA = "2x0000000000000000000000000000000AA"
TOKEN_TESTE = "XXXX.DUMMY.TOKEN.XXXX"
MAILPIT = "http://127.0.0.1:54834"
SITE = "http://localhost:4331"
DEX = "http://127.0.0.1:5570/dex"
CB_HOST = "127.0.0.1:5599"
DEX_CB = f"http://{CB_HOST}/dexcb"
APP_CB = f"http://{CB_HOST}/cb"
DOMINIO = "soberania.digital"

web = httpx.Client(timeout=20)
resultados: list[tuple[bool, str, str]] = []
codigos_vistos: list[str] = []


def ok(cond: bool, nome: str, detalhe: str = "") -> bool:
    resultados.append((bool(cond), nome, detalhe))
    print(f"[{'OK' if cond else 'FALHOU'}] {nome}: {detalhe}", flush=True)
    return bool(cond)


def claims(jwt: str) -> dict:
    p = jwt.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(p + "=" * (-len(p) % 4)))


def pkce() -> tuple[str, str]:
    v = secrets.token_urlsafe(48)
    return v, base64.urlsafe_b64encode(hashlib.sha256(v.encode()).digest()).rstrip(b"=").decode()


def celular_ficticio() -> str:
    """Celular de SP com 9 dígitos, aleatório (só dígitos, sem +)."""
    return "55119" + "".join(random.choices(string.digits, k=8))


def mensagens(numero: str) -> list[dict]:
    return web.get(MOCK + "/_mensagens", params={"number": numero}).json()


def espera_codigo(numero: str, antes: int, segundos: int = 15) -> str:
    fim = time.time() + segundos
    while time.time() < fim:
        m = mensagens(numero)
        if len(m) > antes:
            texto = m[-1]["text"]
            achou = re.fullmatch(
                r"Seu código da Rede pela Soberania Digital: (\d{6})\. Vale por 5 minutos\. Não compartilhe\.", texto
            )
            if not achou:
                raise RuntimeError("texto da mensagem fora do combinado")
            codigos_vistos.append(achou.group(1))
            return achou.group(1)
        time.sleep(0.3)
    raise RuntimeError("o código não chegou ao mock da Evolution")


def usuario_admin(user_id: str) -> dict:
    return web.get(f"{AUTH}/admin/users/{user_id}", headers=ADM).json()


def usuario_por_telefone(numero: str) -> dict | None:
    r = web.get(f"{AUTH}/admin/users", headers=ADM, params={"per_page": 1000}).json()
    return next((u for u in r.get("users", []) if u.get("phone") == numero), None)


def emails_no_mailpit(email: str) -> int:
    r = web.get(MAILPIT + "/api/v1/search", params={"query": f'to:"{email}"'})
    return int(r.json().get("messages_count", 0)) if r.status_code == 200 else -1


def novo_cliente(nome: str, redirect: str) -> dict:
    r = web.post(
        AUTH + "/admin/oauth/clients",
        headers=ADM,
        # Como o cliente `dex` de produção: o conector do Dex manda o segredo no corpo
        # (basicAuthUnsupported: true), então o cliente é client_secret_post.
        json={"client_name": nome, "redirect_uris": [redirect], "client_type": "confidential",
              "token_endpoint_auth_method": "client_secret_post"},
    )
    r.raise_for_status()
    return r.json()


# ------------------------------ site e Dex ------------------------------


class Site:
    def __init__(self, dex_client_id: str):
        env = {
            **os.environ,
            "PUBLIC_SUPABASE_URL": API,
            "PUBLIC_SUPABASE_ANON_KEY": K["ANON_KEY"],
            "SUPABASE_SERVICE_ROLE_KEY": K["SERVICE_ROLE_KEY"],
            "ENTRAR_DEX_CLIENT_ID": dex_client_id,
            "ASTRO_TELEMETRY_DISABLED": "1",
        }
        self.log = open(T2B_DIR / "astro.log", "w")
        self.p = subprocess.Popen(
            ["npx", "astro", "dev", "--port", "4331", "--host", "localhost"],
            cwd=SITE_DIR, env=env, stdout=self.log, stderr=subprocess.STDOUT, start_new_session=True,
        )
        for _ in range(120):
            try:
                if web.get(SITE + "/entrar").status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.5)
        raise RuntimeError("astro dev não subiu (ver astro.log)")

    def fecha(self) -> None:
        try:
            os.killpg(self.p.pid, 15)
            self.p.wait(10)
        except Exception:  # noqa: BLE001
            os.killpg(self.p.pid, 9)
        self.log.close()


# Igual ao dex-id de produção (values.yaml do branch piloto/t2b-celular): sessões,
# os dois autenticadores configurados e defaultMFAChain vazio.
class Dex:
    def __init__(self, cli: dict):
        cfg = f"""issuer: {DEX}
storage: {{type: memory}}
web: {{http: 127.0.0.1:5570}}
oauth2: {{skipApprovalScreen: true, responseTypes: [code]}}
sessions:
  cookieName: dex_t2b_session
  absoluteLifetime: 24h
  validIfNotUsedFor: 1h
mfa:
  authenticators:
  - id: totp-1
    type: TOTP
    config: {{issuer: "Rede (teste T2b)"}}
    connectorTypes: [oidc]
  - id: webauthn-1
    type: WebAuthn
    config:
      rpDisplayName: Rede (teste T2b)
      rpID: localhost
      rpOrigins: ["http://localhost:5570"]
      attestationPreference: none
      userVerification: preferred
      authenticatorAttachment: ""
      timeout: 60s
    connectorTypes: [oidc]
  defaultMFAChain: []
connectors:
- type: oidc
  id: supabase
  name: Conta da Rede
  config:
    issuer: {AUTH}
    clientID: {cli['client_id']}
    clientSecret: {cli['client_secret']}
    redirectURI: {DEX}/callback
    scopes: [openid, email, profile]
    pkceChallenge: S256
    basicAuthUnsupported: true
    userNameKey: email
staticClients:
- id: app-t2b
  name: app-t2b
  secret: segredo-t2b
  redirectURIs: ['{DEX_CB}']
enablePasswordDB: false
"""
        self.tmp = Path(tempfile.mkdtemp(prefix="t2b-dex-", dir=T2B_DIR))
        (self.tmp / "config.yaml").write_text(cfg)
        os.chmod(self.tmp, 0o755)
        os.chmod(self.tmp / "config.yaml", 0o644)
        subprocess.run(["docker", "rm", "-f", "t2b-dex"], capture_output=True)
        subprocess.run(
            ["docker", "run", "-d", "--rm", "--name", "t2b-dex", "--network", "host",
             "-e", "DEX_SESSIONS_ENABLED=true",
             "-v", f"{self.tmp}/config.yaml:/etc/dex/config.yaml:ro",
             "ghcr.io/dexidp/dex:v2.46.1", "dex", "serve", "/etc/dex/config.yaml"],
            check=True, capture_output=True,
        )
        for _ in range(40):
            try:
                if web.get(DEX + "/.well-known/openid-configuration").status_code == 200:
                    return
            except httpx.HTTPError:
                pass
            time.sleep(0.5)
        raise RuntimeError("Dex não subiu: " + self.log())

    def log(self) -> str:
        r = subprocess.run(["docker", "logs", "--tail", "20", "t2b-dex"], capture_output=True, text=True)
        return r.stdout + r.stderr

    def fecha(self) -> None:
        subprocess.run(["docker", "rm", "-f", "t2b-dex"], capture_output=True)
        shutil.rmtree(self.tmp, ignore_errors=True)

    @staticmethod
    def url_auth(state: str) -> str:
        q = {"response_type": "code", "client_id": "app-t2b", "redirect_uri": DEX_CB,
             "scope": "openid email profile", "state": state}
        return DEX + "/auth?" + urlencode(q)

    @staticmethod
    def token(code: str) -> httpx.Response:
        return web.post(DEX + "/token", data={"grant_type": "authorization_code", "code": code,
                                               "redirect_uri": DEX_CB}, auth=("app-t2b", "segredo-t2b"))


def abre_chromium(pw):
    try:
        return pw.chromium.launch(headless=True)
    except Exception as e:  # noqa: BLE001
        if "Executable doesn't exist" not in str(e):
            raise
        exe = shutil.which("chromium") or "/usr/sbin/chromium"
        print(f"(usando Chromium do sistema: {exe})", flush=True)
        return pw.chromium.launch(headless=True, executable_path=exe)


class Callback(http.server.BaseHTTPRequestHandler):
    """Os callbacks dos apps (127.0.0.1:5599) só respondem 200; o code é lido das visitas."""

    def do_GET(self):  # noqa: N802
        self.send_response(200)
        self.send_header("Content-Type", "text/plain")
        self.end_headers()
        self.wfile.write(b"ok")

    def log_message(self, *a):  # silencioso: a URL tem o code
        pass


def sobe_callback() -> http.server.HTTPServer:
    srv = http.server.HTTPServer(("127.0.0.1", 5599), Callback)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


def novo_contexto(browser):
    """Contexto limpo; guarda todas as URLs pedidas (o code chega no callback)."""
    # Sem o service worker do PWA: com ele, o route do Playwright não intercepta os
    # redirecionamentos que começam numa navegação controlada pelo worker.
    ctx = browser.new_context(service_workers="block")
    visitas: list[str] = []
    ctx.on("request", lambda req: visitas.append(req.url))
    return ctx, ctx.new_page(), visitas


def code_de(visitas: list[str], caminho: str) -> str | None:
    for u in visitas:
        p = urlparse(u)
        if p.netloc == CB_HOST and p.path == caminho:
            q = parse_qs(p.query)
            if "code" in q:
                return q["code"][0]
    return None


def espera_callback(page, visitas: list[str], caminho: str, segundos: int = 20) -> str | None:
    fim = time.time() + segundos
    while time.time() < fim:
        c = code_de(visitas, caminho)
        if c:
            return c
        page.wait_for_timeout(200)
    return None


def espera_turnstile(page, form: str, segundos: int = 60) -> None:
    """Espera o widget do Turnstile (sitekey de teste) pôr o token no formulário."""
    try:
        page.wait_for_function(
            """(f) => { const i = document.querySelector(f + ' input[name="cf-turnstile-response"]');
                       return !!i && i.value.length > 0; }""",
            arg=form,
            timeout=segundos * 1000,
        )
    except Exception:
        page.screenshot(path=str(T2B_DIR / "turnstile-falhou.png"))
        print("(sem token do Turnstile; tela em turnstile-falhou.png; url=" + page.url + ")", flush=True)
        raise


def otp_api(numero: str, token: str | None) -> httpx.Response:
    corpo = {"phone": numero, "channel": "sms", "create_user": True}
    if token is not None:
        corpo["gotrue_meta_security"] = {"captcha_token": token}
    return web.post(AUTH + "/otp", headers=ANON, json=corpo)


def recria_auth(secreta: str) -> None:
    """Recria o Auth com outra secreta do Turnstile e sobe a ponte de novo (ela usa a rede do Auth)."""
    auth_local.recria({"GOTRUE_SECURITY_CAPTCHA_SECRET": secreta}, API, K["ANON_KEY"])
    subprocess.run(["bash", str(Path(__file__).with_name("sobe_ponte.sh")), "start"], check=True,
                   capture_output=True)


def entra_celular(page, numero: str, codigo_errado: str | None = None) -> tuple[str, bool]:
    """Na tela /entrar: digita o celular (com máscara), lê o código no mock e entra.
    Devolve (código, aviso de erro apareceu para o código errado)."""
    page.wait_for_url("**/entrar?next=**")
    antes = len(mensagens(numero))
    nacional = numero[2:]
    page.fill("#celular", f"({nacional[:2]}) {nacional[2:7]}-{nacional[7:]}")
    espera_turnstile(page, "form[data-etapa=celular]")
    page.click("button[name=acao][value=enviar]")
    page.wait_for_selector("form[data-etapa=codigo]")
    codigo = espera_codigo(numero, antes)
    recusou = False
    if codigo_errado:
        errado = next(c for c in (codigo_errado, "000000", "111111") if c != codigo)
        page.fill("#codigo", errado)
        page.click("button[name=acao][value=verificar]")
        page.wait_for_load_state("load")
        recusou = page.locator("[data-erro]").count() == 1 and page.locator("form[data-etapa=codigo]").count() == 1
    page.fill("#codigo", codigo)
    page.click("button[name=acao][value=verificar]")
    return codigo, recusou


def escolhe_usuario(page, nome: str) -> str:
    """Em /entrar/usuario: nome -> sugestão. Devolve a sugestão mostrada."""
    page.wait_for_selector("form[data-etapa=nome]")
    page.fill("#nome", nome)
    page.click("button[name=acao][value=nome]")
    page.wait_for_selector("form[data-etapa=usuario]")
    return page.input_value("#usuario")


def grava(page, usuario: str) -> str | None:
    """Tenta gravar `usuario`. Devolve o texto do erro, ou None se saiu da página."""
    page.fill("#usuario", usuario)
    with page.expect_navigation():
        page.evaluate("() => { document.querySelector('#usuario').form.noValidate = true; }")
        page.click("button[name=acao][value=gravar]")
    if page.locator("[data-erro]").count():
        return page.inner_text("[data-erro]")
    return None


def sufixo() -> str:
    return "".join(random.choices(string.ascii_lowercase, k=5))


# ------------------------------ casos ------------------------------


def main() -> int:
    dex_cli = novo_cliente("dex-t2b", DEX + "/callback")
    direto = novo_cliente("dex-tipo-t2b", APP_CB)
    cb = sobe_callback()
    site = dex = None
    tel_a = celular_ficticio()
    tel_b = celular_ficticio()
    s = sufixo()
    nome_a = f"Maria José Ção {s}"
    try:
        site = Site(dex_cli["client_id"])
        dex = Dex(dex_cli)
        with sync_playwright() as pw:
            browser = abre_chromium(pw)

            # ---- 1. cadastro novo pelo Dex, sem TOTP ----
            ctx, page, vis = novo_contexto(browser)
            page.goto(Dex.url_auth("caso1"))
            page.wait_for_url("**/entrar?next=**")
            sem_senha = page.locator("input[name=senha]").count() == 0
            page.fill("#celular", "123")
            page.click("button[name=acao][value=enviar]")
            page.wait_for_load_state("load")
            recusou_tel = page.locator("[data-erro]").count() == 1 and page.locator("form[data-etapa=celular]").count() == 1
            ok(sem_senha and recusou_tel, "1. tela só com celular (sem senha); número inválido é recusado")
            codigo_a, _ = entra_celular(page, tel_a)
            page.wait_for_url("**/entrar/usuario?next=**")
            sugestao = escolhe_usuario(page, nome_a)
            esperado = f"maria.jose.cao.{s}"
            ok(sugestao == esperado, "1a. sugestão de usuário derivada do nome", f"{nome_a!r} -> {sugestao!r}")
            usuario_a = sugestao
            erro = grava(page, usuario_a)
            code = espera_callback(page, vis, "/dexcb")
            passou_mfa = any("/mfa/" in u for u in vis)
            t = Dex.token(code) if code else None
            c = claims(t.json()["id_token"]) if t is not None and t.status_code == 200 else {}
            ok(
                erro is None and code is not None and not passou_mfa and c.get("email") == f"{usuario_a}@{DOMINIO}"
                and c.get("email_verified") is True,
                "1b. cadastro chega ao token do app pelo Dex, sem TOTP, com o e-mail-identificador",
                f"erro={erro!r}; code do Dex={'sim' if code else 'não'}; passou por /mfa={passou_mfa}; "
                f"/dex/token={t.status_code if t is not None else '-'}; email={c.get('email')}; "
                f"email_verified={c.get('email_verified')}",
            )
            sub_a = c.get("sub")
            u = usuario_por_telefone(tel_a) or {}
            ok(
                u.get("email") == f"{usuario_a}@{DOMINIO}" and bool(u.get("email_confirmed_at"))
                and u.get("user_metadata", {}).get("nome") == nome_a
                and u.get("user_metadata", {}).get("usuario") == usuario_a
                and bool(u.get("phone_confirmed_at")),
                "1c. conta gravada: e-mail confirmado, nome e usuário no user_metadata, celular confirmado",
                f"email={u.get('email')}; email_confirmed_at={'sim' if u.get('email_confirmed_at') else 'não'}; "
                f"user_metadata={u.get('user_metadata')}; phone={u.get('phone')}",
            )
            n_mail = emails_no_mailpit(f"{usuario_a}@{DOMINIO}")
            ok(n_mail == 0, "1d. nenhum e-mail enviado ao identificador", f"mensagens no Mailpit={n_mail}")
            page.goto(SITE + "/entrar")
            ok(
                page.locator("[data-logado]").inner_text().strip() == f"{usuario_a}@{DOMINIO}",
                "1e. sessão aberta no site",
                page.locator("[data-logado]").inner_text().strip(),
            )
            ctx.close()

            # ---- 2 e 3. segundo login do mesmo celular, com um código errado antes ----
            ctx, page, vis = novo_contexto(browser)
            page.goto(Dex.url_auth("caso3"))
            _, recusou = entra_celular(page, tel_a, codigo_errado="000000")
            ok(recusou, "2. código errado é recusado e a tela continua no código")
            code = espera_callback(page, vis, "/dexcb")
            pediu_usuario = any("/entrar/usuario" in x for x in vis)
            t = Dex.token(code) if code else None
            c = claims(t.json()["id_token"]) if t is not None and t.status_code == 200 else {}
            ok(
                code is not None and not pediu_usuario and c.get("sub") == sub_a
                and c.get("email") == f"{usuario_a}@{DOMINIO}",
                "3. segundo login do mesmo celular não pede usuário e mantém o sub",
                f"code={'sim' if code else 'não'}; passou por /entrar/usuario={pediu_usuario}; "
                f"sub igual={c.get('sub') == sub_a}; email={c.get('email')}",
            )
            ctx_a, page_a, vis_a = ctx, page, vis  # sessão da conta A no site, usada no caso 5

            # ---- 4. segunda conta: reservado, já usado, mal formado ----
            ctx, page, vis = novo_contexto(browser)
            page.goto(Dex.url_auth("caso4"))
            entra_celular(page, tel_b)
            page.wait_for_url("**/entrar/usuario?next=**")
            sug_admin = escolhe_usuario(page, "Admin")
            e_res = grava(page, "admin")
            e_res2 = grava(page, "su.porte")
            e_uso = grava(page, usuario_a)
            e_curto = grava(page, "ab")
            e_ponto = grava(page, ".maria")
            e_acento = grava(page, "joão")
            ok(
                sug_admin != "admin" and all(x and "reservado" in x for x in (e_res, e_res2))
                and e_uso is not None and "em uso" in e_uso
                and all(x is not None for x in (e_curto, e_ponto, e_acento)),
                "4. usuário reservado, já usado ou mal formado é recusado",
                f"sugestão para 'Admin'={sug_admin!r}; admin={e_res!r}; su.porte={e_res2!r}; "
                f"já usado={e_uso!r}; 'ab'={e_curto!r}; '.maria'={e_ponto!r}; 'joão'={e_acento!r}",
            )
            usuario_b = f"conta.b.{s}"
            e_ok = grava(page, usuario_b)
            code = espera_callback(page, vis, "/dexcb")
            t = Dex.token(code) if code else None
            c = claims(t.json()["id_token"]) if t is not None and t.status_code == 200 else {}
            ok(
                e_ok is None and c.get("email") == f"{usuario_b}@{DOMINIO}",
                "4b. depois das recusas, um usuário livre grava e segue até o token",
                f"email={c.get('email')}",
            )
            ctx.close()

            # ---- 5. mudar o usuário da conta A ----
            page_a.goto(SITE + "/entrar/usuario")
            atual = page_a.input_value("#usuario")
            usuario_a2 = f"maria.nova.{s}"
            e_mudar = grava(page_a, usuario_a2)
            aviso = page_a.inner_text("[data-aviso]") if page_a.locator("[data-aviso]").count() else ""
            u = usuario_por_telefone(tel_a) or {}
            ok(
                atual == usuario_a and e_mudar is None and usuario_a2 in aviso
                and u.get("email") == f"{usuario_a2}@{DOMINIO}" and u.get("user_metadata", {}).get("usuario") == usuario_a2,
                "5a. mudar o usuário em /entrar/usuario",
                f"antes={atual!r}; aviso={aviso!r}; e-mail agora={u.get('email')}",
            )
            # id_token do OAuth server do Supabase, cliente direto (confidencial, como o dex).
            v, ch = pkce()
            q = {"response_type": "code", "client_id": direto["client_id"], "redirect_uri": APP_CB,
                 "scope": "openid email profile", "state": "caso5", "code_challenge": ch,
                 "code_challenge_method": "S256"}
            page_a.goto(AUTH + "/oauth/authorize?" + urlencode(q))
            page_a.wait_for_selector("[data-consentimento]")
            page_a.click("button[name=acao][value=approve]")
            code = espera_callback(page_a, vis_a, "/cb")
            r = web.post(AUTH + "/oauth/token", data={"grant_type": "authorization_code", "code": code,
                                                        "redirect_uri": APP_CB, "code_verifier": v,
                                                        "client_id": direto["client_id"],
                                                        "client_secret": direto["client_secret"]}) if code else None
            ci = claims(r.json()["id_token"]) if r is not None and r.status_code == 200 else {}
            ok(
                ci.get("email") == f"{usuario_a2}@{DOMINIO}" and ci.get("email_verified") is True,
                "5b. id_token do OAuth server do Supabase traz o e-mail-identificador novo",
                f"/oauth/token={r.status_code if r is not None else '-'}; email={ci.get('email')}; "
                f"email_verified={ci.get('email_verified')}; claims={sorted(ci)}",
            )
            antes = len(vis_a)
            page_a.goto(Dex.url_auth("caso5"))
            code = None
            fim = time.time() + 20
            while time.time() < fim and not code:
                code = code_de(vis_a[antes:], "/dexcb")
                page_a.wait_for_timeout(200)
            t = Dex.token(code) if code else None
            c = claims(t.json()["id_token"]) if t is not None and t.status_code == 200 else {}
            # Achado: com DEX_SESSIONS_ENABLED, a sessão do Dex guarda as claims do
            # login anterior; o e-mail novo só chega num login novo no Dex.
            print(
                f"[INFO] 5c. sessão do Dex aberta antes da troca: email={c.get('email')} "
                f"(antigo={c.get('email') == f'{usuario_a}@{DOMINIO}'}); sub igual={c.get('sub') == sub_a}",
                flush=True,
            )
            ctx_a.close()

            ctx, page, vis = novo_contexto(browser)
            page.goto(Dex.url_auth("caso5d"))
            entra_celular(page, tel_a)
            code = espera_callback(page, vis, "/dexcb")
            t = Dex.token(code) if code else None
            c = claims(t.json()["id_token"]) if t is not None and t.status_code == 200 else {}
            ok(
                c.get("email") == f"{usuario_a2}@{DOMINIO}" and c.get("sub") == sub_a
                and not any("/entrar/usuario" in x for x in vis),
                "5d. login novo pelo Dex traz o e-mail novo, o mesmo sub e não pede usuário",
                f"email={c.get('email')}; sub igual={c.get('sub') == sub_a}",
            )
            ctx.close()

            # ---- 6. log da ponte ----
            log = subprocess.run(["docker", "logs", "t2b-ponte"], capture_output=True, text=True).stdout
            vazou = [x for x in codigos_vistos if x in log]
            ok(
                not vazou and tel_a not in log and f"***{tel_a[-4:]}" in log,
                "6. o log da ponte não tem o código e mostra o telefone mascarado",
                f"códigos vistos={len(codigos_vistos)}; algum no log={bool(vazou)}; mascarado=***{tel_a[-4:]} presente",
            )

            # ---- 7. CAPTCHA (Turnstile, chaves de teste do Cloudflare) ----
            tel_c = celular_ficticio()
            sem = otp_api(tel_c, None)
            com = otp_api(tel_c, TOKEN_TESTE)
            ok(
                sem.status_code == 400 and sem.json().get("error_code") == "captcha_failed" and com.status_code == 200,
                "7a. com a secreta que passa: sem token o Auth recusa; com o token de teste envia",
                f"sem token={sem.status_code} {sem.json().get('error_code')}; com token={com.status_code}",
            )
            recria_auth(TURNSTILE_FALHA)
            try:
                tel_d = celular_ficticio()
                r = otp_api(tel_d, TOKEN_TESTE)
                ctx, page, vis = novo_contexto(browser)
                page.goto(SITE + "/entrar")
                nacional = tel_d[2:]
                page.fill("#celular", f"({nacional[:2]}) {nacional[2:7]}-{nacional[7:]}")
                espera_turnstile(page, "form[data-etapa=celular]")
                page.click("button[name=acao][value=enviar]")
                page.wait_for_load_state("load")
                erro = page.inner_text("[data-erro]") if page.locator("[data-erro]").count() else ""
                ctx.close()
                ok(
                    r.status_code == 400 and r.json().get("error_code") == "captcha_failed"
                    and "robô" in erro and not mensagens(tel_d),
                    "7b. com a secreta que sempre falha: o Auth recusa e a tela avisa, sem código enviado",
                    f"/otp={r.status_code} {r.json().get('error_code')}; tela={erro!r}; mensagens no mock={len(mensagens(tel_d))}",
                )
            finally:
                recria_auth(TURNSTILE_PASSA)
            browser.close()

    finally:
        if dex:
            dex.fecha()
        if site:
            site.fecha()
        cb.shutdown()

    falhas = [n for c, n, _ in resultados if not c]
    print(f"{len(resultados) - len(falhas)}/{len(resultados)} verificações passaram.")
    return 1 if falhas else 0


if __name__ == "__main__":
    sys.exit(main())
