// Entrada: lê a configuração das variáveis e sobe o servidor.
import { lerSegredos } from './assinatura.js';
import { criarEnvio } from './evolution.js';
import { criarServidor, logJson } from './servidor.js';

const obrigatoria = (nome) => {
  const v = process.env[nome]?.trim();
  if (!v) {
    logJson('config_faltando', { variavel: nome });
    process.exit(1);
  }
  return v;
};
const numero = (nome, padrao) => {
  const v = Number(process.env[nome] ?? padrao);
  return Number.isFinite(v) && v > 0 ? v : padrao;
};

let chaves;
try {
  chaves = lerSegredos(obrigatoria('HOOK_SECRET'));
} catch (e) {
  logJson('config_invalida', { variavel: 'HOOK_SECRET', motivo: e.message });
  process.exit(1);
}

const config = {
  chaves,
  tolerancia: numero('TOLERANCIA_S', 300),
  porTelefone: { maximo: numero('LIMITE_POR_TELEFONE', 3), janelaMs: numero('JANELA_TELEFONE_S', 600) * 1000 },
  global: { maximo: numero('LIMITE_GLOBAL', 60), janelaMs: numero('JANELA_GLOBAL_S', 600) * 1000 },
  paises: (process.env.PAISES_PERMITIDOS ?? '55')
    .split(',')
    .map((s) => s.trim())
    .filter(Boolean),
};

const enviar = criarEnvio({
  url: obrigatoria('EVOLUTION_URL'),
  apikey: obrigatoria('EVOLUTION_APIKEY'),
  instancia: obrigatoria('EVOLUTION_INSTANCIA'),
  // O gotrue espera o gancho por 5 s; a Evolution tem de responder antes.
  timeoutMs: numero('EVOLUTION_TIMEOUT_MS', 4000),
});

const porta = numero('PORT', 8080);
const servidor = criarServidor(config, { enviar });
servidor.listen(porta, process.env.HOST ?? '0.0.0.0', () => logJson('pronto', { porta }));

for (const sinal of ['SIGTERM', 'SIGINT']) {
  process.on(sinal, () => servidor.close(() => process.exit(0)));
}
