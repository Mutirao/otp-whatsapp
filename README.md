# otp-whatsapp

Ponte pequena entre o gancho **Send SMS** do Supabase Auth e a **Evolution API**.
O Supabase gera o código. A ponte só entrega o código por WhatsApp.

Node 22, sem dependências.

## Como funciona

1. A pessoa pede o código em `/entrar` (`signInWithOtp` com `channel: 'sms'`).
2. O Auth (gotrue) chama `POST /gancho/send-sms` com `{user, sms: {otp, phone}}`.
   O pedido vem assinado no padrão Standard Webhooks.
3. A ponte confere a assinatura e o horário. Depois confere os limites.
4. A ponte manda pela Evolution: `POST {EVOLUTION_URL}/message/sendText/{EVOLUTION_INSTANCIA}`.
   O texto é: `Seu código da Rede pela Soberania Digital: 123456. Vale por 5 minutos. Não compartilhe.`
5. O Auth continua conferindo o código, a validade e o limite dele.

## Respostas (formato do gotrue v2.197)

| Situação | HTTP | Corpo |
|---|---|---|
| enviado | 200 | `{}` |
| limite por telefone ou global | 200 | `{"error":{"http_code":429,"message":"..."}}` |
| número fora do Brasil | 200 | `{"error":{"http_code":400,...}}` |
| falha da Evolution | 200 | `{"error":{"http_code":503,...}}` |
| sem assinatura, assinatura errada, vencida ou repetida | 401 | `{"error":{...}}` |
| corpo inválido | 400 | `{"error":{...}}` |

O gotrue só lê o corpo quando a resposta é 200 ou 202. Por isso as recusas
"de negócio" vão com 200 e o erro no corpo. Assim a mensagem chega a quem pediu.
Com 401 e 400, o gotrue responde um erro 500 genérico.

## Variáveis

| Nome | Padrão | Para quê |
|---|---|---|
| `HOOK_SECRET` | obrigatória | segredo do gancho, `v1,whsec_<base64>`; vários com `\|` (troca sem parada) |
| `EVOLUTION_URL` | obrigatória | ex.: `http://evolution-api.evolution-api.svc:8080` |
| `EVOLUTION_APIKEY` | obrigatória | chave da Evolution (cabeçalho `apikey`) |
| `EVOLUTION_INSTANCIA` | obrigatória | nome da instância com o número da Rede |
| `EVOLUTION_TIMEOUT_MS` | `4000` | o gotrue espera o gancho por 5 s |
| `LIMITE_POR_TELEFONE` / `JANELA_TELEFONE_S` | `3` / `600` | 3 códigos por número a cada 10 min |
| `LIMITE_GLOBAL` / `JANELA_GLOBAL_S` | `60` / `600` | teto de envios de todos os números |
| `TOLERANCIA_S` | `300` | diferença máxima de relógio aceita |
| `PAISES_PERMITIDOS` | `55` | prefixos aceitos, separados por vírgula; vazio aceita todos |
| `PORT` / `HOST` | `8080` / `0.0.0.0` | onde escutar |

Com o segredo fora do formato (por exemplo `TROCAR`), a ponte não sobe.

Os limites ficam em memória. Rode uma réplica só.

## Logs

Uma linha JSON por evento: `enviado`, `limite`, `recusado`, `falha_envio`.
O código **nunca** vai para o log. O telefone aparece só com os 4 últimos dígitos (`***4321`).

## Rotas

- `POST /gancho/send-sms`: o gancho.
- `GET /saude`: `{"ok":true}`.

## Testes

```sh
npm test
```

O teste sobe a ponte e um mock HTTP da Evolution. Casos: assinatura válida,
inválida, vencida e repetida; limites; falha, tempo esgotado e queda da Evolution.

`dev/mock-evolution.js` é um mock da Evolution para o teste de ponta a ponta.
Ele grava as mensagens e as devolve em `GET /_mensagens?number=55...`.

O teste de ponta a ponta (Supabase local, site, Dex e esta ponte) está em `e2e/`.

## Imagem

```sh
docker build -t otp-whatsapp .
```

Roda como o usuário `node` (uid 1000), sem root.

## Licença

MIT.
