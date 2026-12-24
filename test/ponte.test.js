import { test } from 'node:test';
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { randomBytes } from 'node:crypto';
import { assinar, lerSegredos } from '../src/assinatura.js';
import { criarEnvio } from '../src/evolution.js';
import { criarServidor } from '../src/servidor.js';

const SEGREDO = `v1,whsec_${randomBytes(32).toString('base64')}`;
const OUTRO = `v1,whsec_${randomBytes(32).toString('base64')}`;
const [CHAVE] = lerSegredos(SEGREDO);
const [CHAVE_OUTRA] = lerSegredos(OUTRO);
const OTP = '482913';

function subir({ enviar, agoraMs, porTelefone = { maximo: 3, janelaMs: 600_000 }, global = { maximo: 100, janelaMs: 600_000 } }) {
  const logs = [];
  const srv = criarServidor(
    { chaves: [CHAVE], tolerancia: 300, porTelefone, global, paises: ['55'] },
    { enviar, agoraMs, log: (evento, campos) => logs.push(JSON.stringify({ evento, ...campos })) }
  );
  return new Promise((ok) =>
    srv.listen(0, '127.0.0.1', () => ok({ srv, logs, base: `http://127.0.0.1:${srv.address().port}` }))
  );
}

let seq = 0;
function pedido(base, { telefone = '5511987654321', chave = CHAVE, ts = Math.floor(Date.now() / 1000), assinatura, id } = {}) {
  const corpo = JSON.stringify({ user: { id: 'u1', phone: telefone }, sms: { otp: OTP, phone: telefone } });
  const msgId = id ?? `msg_${++seq}`;
  const headers = { 'Content-Type': 'application/json' };
  if (assinatura !== null) {
    headers['webhook-id'] = msgId;
    headers['webhook-timestamp'] = String(ts);
    headers['webhook-signature'] = assinatura ?? `v1,${assinar(chave, msgId, ts, corpo)}`;
  }
  return fetch(`${base}/gancho/send-sms`, { method: 'POST', headers, body: corpo });
}

const enviados = () => {
  const lista = [];
  const enviar = async (numero, texto) => {
    lista.push({ numero, texto });
    return { ok: true };
  };
  return { lista, enviar };
};

test('assinatura válida: envia pela Evolution e responde 200 {}', async () => {
  const e = enviados();
  const { srv, logs, base } = await subir({ enviar: e.enviar });
  const r = await pedido(base);
  assert.equal(r.status, 200);
  assert.match(r.headers.get('content-type'), /^application\/json/);
  assert.deepEqual(await r.json(), {});
  assert.equal(e.lista.length, 1);
  assert.equal(e.lista[0].numero, '5511987654321');
  assert.equal(
    e.lista[0].texto,
    `Seu código da Rede pela Soberania Digital: ${OTP}. Vale por 5 minutos. Não compartilhe.`
  );
  const tudo = logs.join('\n');
  assert.ok(!tudo.includes(OTP), 'o código não pode ir para o log');
  assert.ok(!tudo.includes('987654321'), 'o telefone só aparece mascarado');
  assert.ok(tudo.includes('***4321'));
  srv.close();
});

test('aceita a lista de assinaturas que o gotrue junta com ", "', async () => {
  const e = enviados();
  const { srv, base } = await subir({ enviar: e.enviar });
  const ts = Math.floor(Date.now() / 1000);
  const corpo = JSON.stringify({ user: { phone: '5511987654321' }, sms: { otp: OTP } });
  const r = await fetch(`${base}/gancho/send-sms`, {
    method: 'POST',
    headers: {
      'webhook-id': 'lista-1',
      'webhook-timestamp': String(ts),
      'webhook-signature': `v1,${assinar(CHAVE_OUTRA, 'lista-1', ts, corpo)}, v1,${assinar(CHAVE, 'lista-1', ts, corpo)}`,
    },
    body: corpo,
  });
  assert.equal(r.status, 200);
  assert.equal(e.lista.length, 1);
  srv.close();
});

test('sem assinatura: 401 e nada é enviado', async () => {
  const e = enviados();
  const { srv, base } = await subir({ enviar: e.enviar });
  const r = await pedido(base, { assinatura: null });
  assert.equal(r.status, 401);
  assert.equal((await r.json()).error.http_code, 401);
  assert.equal(e.lista.length, 0);
  srv.close();
});

test('assinatura com outro segredo ou forjada: 401', async () => {
  const e = enviados();
  const { srv, base } = await subir({ enviar: e.enviar });
  assert.equal((await pedido(base, { chave: CHAVE_OUTRA })).status, 401);
  assert.equal((await pedido(base, { assinatura: 'v1,AAAA' })).status, 401);
  assert.equal((await pedido(base, { assinatura: 'qualquer coisa' })).status, 401);
  assert.equal(e.lista.length, 0);
  srv.close();
});

test('assinatura vencida (fora da janela de 5 min) ou do futuro: 401', async () => {
  const e = enviados();
  const { srv, logs, base } = await subir({ enviar: e.enviar });
  const agora = Math.floor(Date.now() / 1000);
  assert.equal((await pedido(base, { ts: agora - 301 })).status, 401);
  assert.equal((await pedido(base, { ts: agora + 301 })).status, 401);
  assert.equal((await pedido(base, { ts: agora - 290 })).status, 200);
  assert.equal(e.lista.length, 1);
  assert.ok(logs.some((l) => l.includes('fora da janela de tempo')));
  srv.close();
});

test('o mesmo webhook-id não vale duas vezes', async () => {
  const e = enviados();
  const { srv, base } = await subir({ enviar: e.enviar });
  assert.equal((await pedido(base, { id: 'repetido' })).status, 200);
  assert.equal((await pedido(base, { id: 'repetido' })).status, 401);
  assert.equal(e.lista.length, 1);
  srv.close();
});

test('limite por telefone: o 4º pedido em 10 min recebe 429; outro número passa; depois da janela, volta', async () => {
  const e = enviados();
  let agora = Date.now();
  const { srv, base } = await subir({ enviar: e.enviar, agoraMs: () => agora });
  const ts = () => Math.floor(agora / 1000);
  for (let i = 0; i < 3; i++) assert.deepEqual(await (await pedido(base, { ts: ts() })).json(), {});
  const r = await pedido(base, { ts: ts() });
  assert.equal(r.status, 200);
  const corpo = await r.json();
  assert.equal(corpo.error.http_code, 429);
  assert.match(corpo.error.message, /Muitos códigos/);
  assert.deepEqual(await (await pedido(base, { ts: ts(), telefone: '5521912345678' })).json(), {});
  agora += 601_000;
  assert.deepEqual(await (await pedido(base, { ts: ts() })).json(), {});
  assert.equal(e.lista.length, 5);
  srv.close();
});

test('limite global: passa do máximo, recusa qualquer número', async () => {
  const e = enviados();
  const { srv, base } = await subir({ enviar: e.enviar, global: { maximo: 2, janelaMs: 600_000 } });
  assert.deepEqual(await (await pedido(base, { telefone: '5511900000001' })).json(), {});
  assert.deepEqual(await (await pedido(base, { telefone: '5511900000002' })).json(), {});
  const c = await (await pedido(base, { telefone: '5511900000003' })).json();
  assert.equal(c.error.http_code, 429);
  assert.equal(e.lista.length, 2);
  srv.close();
});

test('número fora do Brasil é recusado sem envio', async () => {
  const e = enviados();
  const { srv, base } = await subir({ enviar: e.enviar });
  const c = await (await pedido(base, { telefone: '14155550100' })).json();
  assert.equal(c.error.http_code, 400);
  assert.equal(e.lista.length, 0);
  srv.close();
});

test('falha da Evolution: erro 503 no formato do gotrue, sem código no log', async () => {
  const { srv, logs, base } = await subir({ enviar: async () => ({ ok: false, motivo: 'HTTP 500' }) });
  const r = await pedido(base);
  assert.equal(r.status, 200);
  const c = await r.json();
  assert.equal(c.error.http_code, 503);
  assert.match(c.error.message, /WhatsApp/);
  assert.ok(logs.some((l) => l.includes('falha_envio') && l.includes('HTTP 500')));
  assert.ok(!logs.join('\n').includes(OTP));
  srv.close();
});

// ---- criarEnvio contra um servidor HTTP de verdade (mock da Evolution) ----

function mockEvolution(tratar) {
  const recebidos = [];
  const srv = createServer(async (req, res) => {
    let corpo = '';
    for await (const p of req) corpo += p;
    recebidos.push({ url: req.url, apikey: req.headers.apikey, corpo: JSON.parse(corpo || '{}') });
    tratar(req, res);
  });
  return new Promise((ok) =>
    srv.listen(0, '127.0.0.1', () => ok({ srv, recebidos, url: `http://127.0.0.1:${srv.address().port}` }))
  );
}

test('criarEnvio: manda apikey, instância e corpo certos; 201 = ok', async () => {
  const m = await mockEvolution((req, res) => {
    res.writeHead(201, { 'Content-Type': 'application/json' });
    res.end('{"key":{"id":"x"}}');
  });
  const enviar = criarEnvio({ url: `${m.url}/`, apikey: 'chave-teste', instancia: 'rede', timeoutMs: 1000 });
  assert.deepEqual(await enviar('5511987654321', 'oi'), { ok: true });
  assert.deepEqual(m.recebidos[0], {
    url: '/message/sendText/rede',
    apikey: 'chave-teste',
    corpo: { number: '5511987654321', text: 'oi' },
  });
  m.srv.close();
});

test('criarEnvio: HTTP 500, tempo esgotado e sem conexão viram falha', async () => {
  const m500 = await mockEvolution((req, res) => {
    res.writeHead(500);
    res.end();
  });
  const f500 = criarEnvio({ url: m500.url, apikey: 'k', instancia: 'rede', timeoutMs: 1000 });
  assert.deepEqual(await f500('5511987654321', 'oi'), { ok: false, motivo: 'HTTP 500' });
  m500.srv.close();

  const lento = await mockEvolution(() => {});
  const fLento = criarEnvio({ url: lento.url, apikey: 'k', instancia: 'rede', timeoutMs: 200 });
  assert.deepEqual(await fLento('5511987654321', 'oi'), { ok: false, motivo: 'tempo esgotado' });
  lento.srv.closeAllConnections();
  lento.srv.close();

  const fFora = criarEnvio({ url: 'http://127.0.0.1:1', apikey: 'k', instancia: 'rede', timeoutMs: 500 });
  assert.equal((await fFora('5511987654321', 'oi')).ok, false);
});

test('lerSegredos recusa formato errado', () => {
  assert.throws(() => lerSegredos(''));
  assert.throws(() => lerSegredos('whsec_abc'));
  assert.throws(() => lerSegredos('TROCAR'));
  assert.equal(lerSegredos(`${SEGREDO}|${OUTRO}`).length, 2);
});
