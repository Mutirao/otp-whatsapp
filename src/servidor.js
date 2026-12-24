// Ponte entre o gancho "Send SMS" do Supabase Auth e a Evolution API.
// O gotrue manda POST com {user, sms:{otp, phone}} assinado (Standard Webhooks).
// Respostas no formato que o gotrue lê (internal/hooks/hookshttp, v2.197):
//   - 200 {}                                   enviado;
//   - 200 {error:{http_code, message}}         recusa com código e mensagem que o
//                                              gotrue repassa a quem pediu o código
//                                              (só 200/202 têm o corpo lido);
//   - 401/400                                  assinatura ou corpo inválidos (o
//                                              gotrue responde 500 genérico).
// O código (otp) nunca vai para o log; o telefone aparece só com os 4 últimos.
import { createServer } from 'node:http';
import { conferir } from './assinatura.js';
import { Limite } from './limite.js';

const LIMITE_CORPO = 64 * 1024;

export const mascarar = (numero) => {
  const d = String(numero ?? '').replace(/\D/g, '');
  return d.length >= 4 ? `***${d.slice(-4)}` : '***';
};

export const mensagem = (otp) =>
  `Seu código da Rede pela Soberania Digital: ${otp}. Vale por 5 minutos. Não compartilhe.`;

export function logJson(evento, campos = {}) {
  process.stdout.write(`${JSON.stringify({ t: new Date().toISOString(), evento, ...campos })}\n`);
}

/**
 * config: {chaves, tolerancia, porTelefone:{maximo, janelaMs}, global:{maximo, janelaMs}, paises}
 * deps: {enviar(numero, texto) -> {ok, motivo}, agoraMs() , log(evento, campos)}
 */
export function criarServidor(config, deps) {
  const agoraMs = deps.agoraMs ?? (() => Date.now());
  const log = deps.log ?? logJson;
  const porTelefone = new Limite(config.porTelefone.maximo, config.porTelefone.janelaMs);
  const global = new Limite(config.global.maximo, config.global.janelaMs);
  // webhook-id já usados dentro da janela de tempo: recusa repetição.
  const vistos = new Map();

  const responder = (res, status, corpo) => {
    const txt = JSON.stringify(corpo);
    res.writeHead(status, { 'Content-Type': 'application/json', 'Content-Length': Buffer.byteLength(txt) });
    res.end(txt);
  };
  const recusa = (res, http_code, message) => responder(res, 200, { error: { http_code, message } });

  async function tratar(req, res) {
    if (req.method === 'GET' && req.url === '/saude') return responder(res, 200, { ok: true });
    if (req.method !== 'POST' || req.url !== '/gancho/send-sms') return responder(res, 404, { erro: 'não encontrado' });

    const partes = [];
    let tamanho = 0;
    for await (const p of req) {
      tamanho += p.length;
      if (tamanho > LIMITE_CORPO) return responder(res, 413, { error: { http_code: 413, message: 'corpo grande demais' } });
      partes.push(p);
    }
    const corpo = Buffer.concat(partes).toString('utf8');
    const agora = agoraMs();
    const id = req.headers['webhook-id'];

    const motivo = conferir({
      chaves: config.chaves,
      cabecalhos: req.headers,
      corpo,
      agora: Math.floor(agora / 1000),
      tolerancia: config.tolerancia,
    });
    if (motivo) {
      log('recusado', { motivo });
      return responder(res, 401, { error: { http_code: 401, message: motivo } });
    }
    for (const [k, t] of vistos) if (t < agora - config.tolerancia * 1000) vistos.delete(k);
    if (vistos.has(id)) {
      log('recusado', { motivo: 'webhook-id repetido' });
      return responder(res, 401, { error: { http_code: 401, message: 'webhook-id repetido' } });
    }
    vistos.set(id, agora);

    let dados;
    try {
      dados = JSON.parse(corpo);
    } catch {
      return responder(res, 400, { error: { http_code: 400, message: 'JSON inválido' } });
    }
    const otp = String(dados?.sms?.otp ?? '');
    const numero = String(dados?.sms?.phone || dados?.user?.phone || '').replace(/\D/g, '');
    if (!/^\d{4,10}$/.test(otp) || !/^\d{10,15}$/.test(numero)) {
      log('recusado', { motivo: 'corpo sem telefone ou código', telefone: mascarar(numero) });
      return responder(res, 400, { error: { http_code: 400, message: 'corpo sem telefone ou código' } });
    }
    const tel = mascarar(numero);
    if (config.paises.length && !config.paises.some((p) => numero.startsWith(p))) {
      log('recusado', { motivo: 'país fora da lista', telefone: tel });
      return recusa(res, 400, 'Use um celular do Brasil, com DDD.');
    }

    if (!porTelefone.usar(numero, agora)) {
      log('limite', { escopo: 'telefone', telefone: tel });
      return recusa(res, 429, 'Muitos códigos para este número. Espere alguns minutos e tente de novo.');
    }
    if (!global.usar('*', agora)) {
      log('limite', { escopo: 'global', telefone: tel });
      return recusa(res, 429, 'Muitos pedidos agora. Tente de novo em alguns minutos.');
    }

    const r = await deps.enviar(numero, mensagem(otp));
    if (!r.ok) {
      log('falha_envio', { telefone: tel, motivo: r.motivo });
      return recusa(res, 503, 'Não foi possível enviar o código pelo WhatsApp agora. Tente de novo em instantes.');
    }
    log('enviado', { telefone: tel });
    return responder(res, 200, {});
  }

  const servidor = createServer((req, res) => {
    tratar(req, res).catch(() => {
      log('erro_interno', {});
      if (!res.headersSent) responder(res, 500, { error: { http_code: 500, message: 'erro interno' } });
    });
  });
  const limpeza = setInterval(() => {
    porTelefone.limpar(agoraMs());
    global.limpar(agoraMs());
  }, 60_000);
  limpeza.unref();
  servidor.on('close', () => clearInterval(limpeza));
  return servidor;
}
