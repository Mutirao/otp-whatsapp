// Mock local da Evolution API, só para testes. Grava as mensagens recebidas e
// devolve a lista em GET /_mensagens?number=55... (o e2e lê o código daqui).
// POST /_falhar {"status": 500} faz os próximos envios falharem; {"status": 0} volta ao normal.
// Variáveis: PORT (8081), MOCK_APIKEY (obrigatória), MOCK_INSTANCIA (rede).
import { createServer } from 'node:http';

const apikey = process.env.MOCK_APIKEY;
if (!apikey) {
  console.error('MOCK_APIKEY faltando');
  process.exit(1);
}
const instancia = process.env.MOCK_INSTANCIA ?? 'rede';
const mensagens = [];
let falhar = 0;

const json = (res, status, corpo) => {
  res.writeHead(status, { 'Content-Type': 'application/json' });
  res.end(JSON.stringify(corpo));
};

createServer(async (req, res) => {
  let corpo = '';
  for await (const p of req) corpo += p;
  const url = new URL(req.url, 'http://x');
  if (req.method === 'GET' && url.pathname === '/_mensagens') {
    const n = url.searchParams.get('number');
    return json(res, 200, n ? mensagens.filter((m) => m.number === n) : mensagens);
  }
  if (req.method === 'POST' && url.pathname === '/_falhar') {
    falhar = Number(JSON.parse(corpo || '{}').status ?? 0);
    return json(res, 200, { falhar });
  }
  if (req.method === 'POST' && url.pathname === `/message/sendText/${instancia}`) {
    if (req.headers.apikey !== apikey) return json(res, 401, { status: 401, error: 'Unauthorized' });
    if (falhar) return json(res, falhar, { status: falhar, error: 'falha simulada' });
    const { number, text } = JSON.parse(corpo || '{}');
    mensagens.push({ number, text, em: new Date().toISOString() });
    return json(res, 201, { key: { remoteJid: `${number}@s.whatsapp.net`, fromMe: true, id: `MOCK${mensagens.length}` } });
  }
  json(res, 404, { status: 404 });
}).listen(Number(process.env.PORT ?? 8081), process.env.HOST ?? '127.0.0.1');
