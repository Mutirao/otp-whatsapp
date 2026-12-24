// Envio pela Evolution API v2: POST /message/sendText/{instancia}
// com o cabeçalho apikey e o corpo {"number": "55...", "text": "..."}.
export function criarEnvio({ url, apikey, instancia, timeoutMs, fetchImpl = fetch }) {
  const destino = `${url.replace(/\/$/, '')}/message/sendText/${encodeURIComponent(instancia)}`;
  return async function enviar(numero, texto) {
    let res;
    try {
      res = await fetchImpl(destino, {
        method: 'POST',
        headers: { apikey, 'Content-Type': 'application/json' },
        body: JSON.stringify({ number: numero, text: texto }),
        signal: AbortSignal.timeout(timeoutMs),
      });
    } catch (e) {
      return { ok: false, motivo: e?.name === 'TimeoutError' ? 'tempo esgotado' : 'sem conexão' };
    }
    // Descarta o corpo: pode trazer o texto da mensagem (com o código).
    await res.arrayBuffer().catch(() => undefined);
    if (res.status >= 200 && res.status < 300) return { ok: true };
    return { ok: false, motivo: `HTTP ${res.status}` };
  };
}
