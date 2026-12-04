import type { LeituraSensor, RespostaSensores } from "../api/tipos";

export const LIMITE_TEMPERATURA_C = 50;
export const CAMPOS_AMBIENTAIS = ["temperature", "humidity", "pressure"] as const;

export function camposParaExibicao(dados: RespostaSensores) {
  return dados.campos_consultados.filter(campo => campo !== "rssi" || !dados.campos_ausentes.includes(campo));
}

export function ultimaLeitura(dados: RespostaSensores, campo: string): LeituraSensor | undefined {
  return dados.leituras.reduce<LeituraSensor | undefined>((ultima, atual) => {
    if (atual.campo !== campo || atual.valor === null || !Number.isFinite(atual.valor)
      || !Number.isFinite(Date.parse(atual.instante))) return ultima;
    return !ultima || Date.parse(atual.instante) > Date.parse(ultima.instante) ? atual : ultima;
  }, undefined);
}

export function alertaTemperatura(dados: RespostaSensores) {
  const unidade = dados.unidades.temperature;
  if (dados.agregacao || !dados.unidades_confirmadas || !["C", "°C"].includes(unidade ?? "")) return null;
  const leitura = ultimaLeitura(dados, "temperature");
  return leitura && leitura.valor! > LIMITE_TEMPERATURA_C ? leitura : null;
}

export function valorAmbiental(campo: string, valor: number, unidade: string | null) {
  return campo === "pressure" && unidade === "Pa"
    ? { valor: valor / 100, unidade: "hPa" }
    : { valor, unidade: unidade === "C" ? "°C" : unidade };
}

export function formatarValorAmbiental(campo: string, valor: number | null | undefined, unidade: string | null) {
  if (valor == null || !Number.isFinite(valor)) return "—";
  const exibicao = valorAmbiental(campo, valor, unidade);
  return new Intl.NumberFormat("pt-BR", { maximumFractionDigits: 2 }).format(exibicao.valor) + (exibicao.unidade ? ` ${exibicao.unidade}` : "");
}
