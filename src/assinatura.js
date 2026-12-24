// Conferência da assinatura no padrão Standard Webhooks, como o gotrue manda:
//   webhook-id, webhook-timestamp (segundos), webhook-signature: "v1,<base64>"
//   (com mais de um segredo, várias separadas por ", ").
// A assinatura é HMAC-SHA256(chave, `${id}.${timestamp}.${corpo}`) em base64.
// O segredo vem como "v1,whsec_<base64>"; a chave é o base64 decodificado.
import { createHmac, timingSafeEqual } from 'node:crypto';

/** "v1,whsec_abc|v1,whsec_def" -> [Buffer, Buffer]. Recusa formato errado. */
export function lerSegredos(valor) {
  const partes = String(valor ?? '')
    .split('|')
    .map((s) => s.trim())
    .filter(Boolean);
  if (partes.length === 0) throw new Error('HOOK_SECRET vazio');
  return partes.map((p) => {
    const m = /^v1,whsec_([A-Za-z0-9+/=]{32,88})$/.exec(p);
    if (!m) throw new Error('HOOK_SECRET fora do formato v1,whsec_<base64>');
    return Buffer.from(m[1], 'base64');
  });
}

export function assinar(chave, id, timestamp, corpo) {
  return createHmac('sha256', chave).update(`${id}.${timestamp}.${corpo}`).digest('base64');
}

/**
 * Confere os cabeçalhos. Devolve null se estiver tudo certo, ou o motivo.
 * `agora` em segundos; `tolerancia` em segundos para cada lado.
 */
export function conferir({ chaves, cabecalhos, corpo, agora, tolerancia }) {
  const id = cabecalhos['webhook-id'];
  const ts = cabecalhos['webhook-timestamp'];
  const sig = cabecalhos['webhook-signature'];
  if (!id || !ts || !sig) return 'sem assinatura';
  if (!/^\d{1,12}$/.test(ts)) return 'timestamp inválido';
  if (Math.abs(agora - Number(ts)) > tolerancia) return 'fora da janela de tempo';
  // Pega cada "v1,<base64>" da lista (o gotrue junta com ", ").
  const recebidas = [...String(sig).matchAll(/v1,([A-Za-z0-9+/=]+)/g)].map((m) => Buffer.from(m[1], 'base64'));
  if (recebidas.length === 0) return 'assinatura inválida';
  for (const chave of chaves) {
    const esperada = Buffer.from(assinar(chave, id, ts, corpo), 'base64');
    for (const r of recebidas) {
      if (r.length === esperada.length && timingSafeEqual(r, esperada)) return null;
    }
  }
  return 'assinatura inválida';
}
