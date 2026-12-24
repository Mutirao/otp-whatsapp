# Teste de ponta a ponta local (T2b)

Login da Conta da Rede por celular, com o código por WhatsApp. Tudo local:
nenhum WhatsApp de verdade sai, e nada de produção é tocado.

Cadeia: navegador → Dex v2.46.1 (`defaultMFAChain: []`) → Supabase Auth v2.197
(OAuth server) → site `/entrar` (branch `login-celular`) → gancho Send SMS →
ponte (imagem desta pasta) → mock da Evolution → `/entrar/usuario` → Dex → app.

## Passos

Pasta de rascunho: `T2B_DIR` (padrão `~/.hermes/cache/scratch/t2b`).

1. Memória: `free -m` (pare se `available` < 2048 MB).
2. Supabase local em `$T2B_DIR/supa` (CLI 2.122, a do `crm`):
   ```sh
   cd $T2B_DIR && mkdir -p supa && cd supa && supabase init --force
   python3 <repo>/e2e/config_t2b.py supabase/config.toml   # porta 54831, sms, gancho, oauth_server
   echo '[]' > supabase/signing_keys.json && supabase gen signing-key --algorithm ES256 --append
   mkdir -p supabase/.temp && echo v2.197.0 > supabase/.temp/gotrue-version
   python3 <repo>/e2e/gera_segredos.py                        # segredos.env (600), sem imprimir
   set -a; . ../segredos.env; SUPABASE_AUTH_SMS_TWILIO_AUTH_TOKEN=falso; set +a
   supabase start -x studio,realtime,storage-api,imgproxy,edge-runtime,logflare,vector,supavisor,postgres-meta,postgrest
   python3 <repo>/e2e/grava_chaves.py                         # keys.json (600)
   ```
   A CLI desliga o telefone sem um provedor de SMS. Por isso o `config_t2b.py`
   liga um Twilio de mentira. O gancho tem prioridade sobre ele.
3. Imagem da ponte e containers de teste:
   ```sh
   docker build -t otp-whatsapp:dev <repo>
   bash <repo>/e2e/sobe_ponte.sh start
   ```
   A ponte roda no namespace de rede do Auth (`--network container:`), porque o
   gotrue só aceita gancho `http://` em `localhost`, e o ufw do host barra
   container → host.
4. Site: `npm ci` no worktree do branch `login-celular`.
5. Teste:
   ```sh
   uv run -q --with playwright --with httpx python <repo>/e2e/teste_login_celular.py
   ```
   O teste sobe e derruba o `astro dev` (4331), o Dex (`t2b-dex`, 5570) e o
   callback dos apps (5599). O caso 7 recria o container do Auth com outra secreta
   do Turnstile (`auth_local.py`) e sobe a ponte de novo. Precisa de internet: o
   Auth confere o token no Cloudflare.
6. Limpeza: `bash sobe_ponte.sh stop` e `supabase stop --no-backup`.

## Achados

- CAPTCHA no gotrue v2.197: `GOTRUE_SECURITY_CAPTCHA_ENABLED`, `GOTRUE_SECURITY_CAPTCHA_PROVIDER=turnstile`,
  `GOTRUE_SECURITY_CAPTCHA_SECRET` (e `GOTRUE_SECURITY_CAPTCHA_TIMEOUT`, padrão 10s). Vale para `/otp`,
  `/signup`, `/recover`, `/resend`, `/magiclink` e `/token?grant_type=password`; não vale para `/verify`
  nem para `refresh_token`/`pkce`. Sem token: `400 captcha_failed`.

- O gotrue v2.197 só lê o corpo da resposta do gancho com HTTP 200 ou 202. A ponte
  responde recusas com 200 e `{"error":{"http_code":429,"message":...}}`. O Auth
  devolve ao site `429 error_code=unknown` com a mensagem da ponte.
- Números de `[auth.sms.test_otp]` **não** passam pelo gancho. O teste usa números
  fictícios fora dessa lista para ler o código no mock.
- `GOTRUE_RATE_LIMIT_SMS_SENT` (padrão 30 por hora) vale para todos os números
  juntos. Passou disso, o `/otp` dá `429 over_sms_send_rate_limit` para todo mundo.
- O conector do Dex usa `basicAuthUnsupported: true`. Então o cliente OAuth do
  Supabase tem de ser `client_secret_post`; com `client_secret_basic`, o `/oauth/token` dá 400.
- Com `DEX_SESSIONS_ENABLED`, uma sessão do Dex aberta antes da troca de usuário
  continua entregando o e-mail antigo. O novo chega no próximo login no Dex.
- O Playwright não intercepta o redirecionamento quando a navegação começa numa
  página com service worker. O teste bloqueia o worker e sobe um callback de verdade.
