// Limite em memória por janela deslizante. Serve para uma réplica só; com mais
// réplicas, cada uma conta à parte (o Deployment roda com 1).
export class Limite {
  constructor(maximo, janelaMs) {
    this.maximo = maximo;
    this.janelaMs = janelaMs;
    this.registros = new Map();
  }

  /** Conta um uso de `chave`. Devolve false se já passou do máximo na janela. */
  usar(chave, agoraMs) {
    const desde = agoraMs - this.janelaMs;
    const lista = (this.registros.get(chave) ?? []).filter((t) => t > desde);
    if (lista.length >= this.maximo) {
      this.registros.set(chave, lista);
      return false;
    }
    lista.push(agoraMs);
    this.registros.set(chave, lista);
    return true;
  }

  /** Tira as chaves sem uso recente (chamado de tempos em tempos). */
  limpar(agoraMs) {
    const desde = agoraMs - this.janelaMs;
    for (const [k, lista] of this.registros) {
      if (!lista.some((t) => t > desde)) this.registros.delete(k);
    }
  }
}
