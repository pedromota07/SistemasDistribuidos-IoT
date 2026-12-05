import { describe, expect, it, vi } from "vitest";
import { ErroApi, definirToken, interpretarErro, registrarExpiracao, requisitar } from "../src/api/cliente";
import { validarArquivo } from "../src/componentes/EnvioFotografias";
import { AMPLITUDE_MINIMA, intervaloComDados, limitesEixo, serieParaExibicao } from "../src/componentes/GraficoSerie";
import { gerarCsv, seriesPorCampo } from "../src/paginas/Sensores";
import { formatarHorarioCivil, localParaRfc3339 } from "../src/util/datas";
import { dimensoesOrientadas, lerOrientacaoExif, orientarCaixa } from "../src/util/orientacao";
import { MOTIVO_OCR, aguardandoLeituras, descreverCodigo, rotuloSincronizacao } from "../src/util/rotulos";

describe("rótulo da associação no histórico", () => {
  it("mostra 'Aguardando leituras' só dentro da janela; erro e associação calculada têm rótulo próprio", () => {
    const rotulo = (item: { estado: string; erro_codigo: string | null; estado_associacao: string | null }) =>
      rotuloSincronizacao(item.estado, item.erro_codigo, aguardandoLeituras(item)).texto;
    expect(rotulo({ estado: "pendente", erro_codigo: null, estado_associacao: null })).toBe("Aguardando leituras");
    expect(rotulo({ estado: "pendente", erro_codigo: "destino_indisponivel", estado_associacao: null })).toBe("InfluxDB de metadados indisponível");
    expect(rotulo({ estado: "pendente", erro_codigo: null, estado_associacao: "correspondencia_encontrada" })).toBe("Sincronização pendente");
    expect(rotulo({ estado: "sincronizado", erro_codigo: null, estado_associacao: "correspondencia_encontrada" })).toBe("Sincronizado");
    expect(aguardandoLeituras(undefined)).toBe(false);
  });
});

describe("rótulos da análise", () => {
  it("descreve os códigos de falha emitidos pela API e o motivo do OCR sem citar versão", () => {
    expect(descreverCodigo("resultado_ausente")).toBe("A tarefa terminou sem resultado gravado.");
    expect(descreverCodigo("ocr_falhou")).toBe("O reconhecimento de texto (OCR) falhou.");
    expect(MOTIVO_OCR.sem_deteccao_relevante).not.toMatch(/vers[ãa]o/i);
  });
});

describe("unidades dos gráficos", () => {
  it("converte Pa para hPa sem alterar os pontos de origem nem converter outras unidades", () => {
    const pontos = [{ instante: "2026-12-04T04:54:09Z", valor: 101325 }];
    expect(serieParaExibicao("pressure", "Pa", pontos)).toEqual({
      unidade: "hPa", pontos: [{ ...pontos[0], valor: 1013.25 }],
    });
    expect(pontos[0].valor).toBe(101325);
    expect(serieParaExibicao("pressure", "hPa", pontos).pontos).toBe(pontos);
    expect(serieParaExibicao("pressure", null, pontos).pontos).toBe(pontos);
    expect(serieParaExibicao("temperature", "C", pontos).pontos).toBe(pontos);
  });
});

describe("enquadramento dos gráficos", () => {
  const inicio = Date.parse("2026-12-01T00:00:00Z");
  const dia = 86400_000;
  const periodo = { inicio, fim: inicio + 4 * dia };
  const ponto = (deslocamento: number) => ({ instante: new Date(inicio + deslocamento).toISOString(), valor: 24 });

  it("recorta somente a escala quando as últimas séries ocupam parte do período", () => {
    const primeiro = 4 * dia - 60_000;
    const ultimo = 4 * dia - 15_000;
    expect(intervaloComDados([[ponto(ultimo)], [ponto(primeiro)]], periodo))
      .toEqual({ inicio: inicio + primeiro - 15_000, fim: periodo.fim });
  });

  it("mantém uma margem para ponto isolado e conserva o período com cobertura ampla", () => {
    expect(intervaloComDados([[ponto(0)]], periodo)).toEqual({ inicio, fim: inicio + 15_000 });
    expect(intervaloComDados([[ponto(1000), ponto(4 * dia - 1000)]], periodo)).toBeNull();
    expect(intervaloComDados([[]], periodo)).toBeNull();
  });
});

describe("escala vertical dos gráficos", () => {
  it("amplia oscilações pequenas até a amplitude mínima, com limites redondos que contêm os dados", () => {
    expect(limitesEixo(23.34, 23.49, AMPLITUDE_MINIMA.temperature)).toEqual({ inicio: 22, fim: 24.5, passo: 0.5 });
    expect(limitesEixo(59.7, 60.2, AMPLITUDE_MINIMA.humidity)).toEqual({ inicio: 56, fim: 64, passo: 2 });
    expect(limitesEixo(1013.22, 1013.3, AMPLITUDE_MINIMA.pressure)).toEqual({ inicio: 1012, fim: 1014.5, passo: 0.5 });
  });

  it("mantém a variação real quando ela supera a amplitude mínima", () => {
    expect(limitesEixo(21.8, 25.1, AMPLITUDE_MINIMA.temperature)).toEqual({ inicio: 21, fim: 26, passo: 1 });
    expect(limitesEixo(0.12, 0.13)).toEqual({ inicio: 0.12, fim: 0.13, passo: 0.0025 });
  });

  it("trata série constante, valores negativos e entradas inválidas", () => {
    expect(limitesEixo(23.4, 23.4, AMPLITUDE_MINIMA.temperature)).toEqual({ inicio: 22, fim: 24.5, passo: 0.5 });
    expect(limitesEixo(-60, -60)).toEqual({ inicio: -64, fim: -56, passo: 2 });
    expect(limitesEixo(Number.NaN, 1, 2)).toBeNull();
    expect(limitesEixo(2, 1, 2)).toBeNull();
    for (const [minimo, maximo, amplitude] of [[23.34, 23.49, 2], [-3.7, 12.2, 0], [1013.22, 1013.3, 2], [0, 0, 0]]) {
      const eixo = limitesEixo(minimo, maximo, amplitude)!;
      expect(eixo.inicio).toBeLessThanOrEqual(minimo);
      expect(eixo.fim).toBeGreaterThanOrEqual(maximo);
      expect(eixo.fim - eixo.inicio).toBeGreaterThanOrEqual(amplitude);
    }
  });
});

/** JPEG mínimo com APP1/EXIF contendo só a tag Orientation. */
function jpegComOrientacao(valor: number, pequeno = true) {
  const tiff = new DataView(new ArrayBuffer(26));
  tiff.setUint16(0, pequeno ? 0x4949 : 0x4d4d);
  tiff.setUint16(2, 42, pequeno);
  tiff.setUint32(4, 8, pequeno);
  tiff.setUint16(8, 1, pequeno);
  tiff.setUint16(10, 0x0112, pequeno);
  tiff.setUint16(12, 3, pequeno);
  tiff.setUint32(14, 1, pequeno);
  tiff.setUint16(18, valor, pequeno);
  const app1 = new Uint8Array(4 + 6 + 26);
  const visao = new DataView(app1.buffer);
  visao.setUint16(0, 0xffe1);
  visao.setUint16(2, 2 + 6 + 26);
  app1.set([0x45, 0x78, 0x69, 0x66, 0, 0], 4);
  app1.set(new Uint8Array(tiff.buffer), 10);
  const bytes = new Uint8Array(2 + app1.length + 2);
  bytes.set([0xff, 0xd8], 0);
  bytes.set(app1, 2);
  bytes.set([0xff, 0xd9], 2 + app1.length);
  return bytes.buffer;
}

describe("orientação EXIF", () => {
  it("lê a tag nas duas ordens de bytes e cai para 1 sem EXIF", () => {
    expect(lerOrientacaoExif(jpegComOrientacao(6))).toBe(6);
    expect(lerOrientacaoExif(jpegComOrientacao(8, false))).toBe(8);
    expect(lerOrientacaoExif(new Uint8Array([0x89, 0x50, 0x4e, 0x47]).buffer)).toBe(1);
    expect(lerOrientacaoExif(jpegComOrientacao(42))).toBe(1);
  });

  it("transforma caixas dos pixels armazenados para a imagem exibida", () => {
    const original = { largura: 400, altura: 300 };
    const caixa = { x_min: 10, y_min: 20, x_max: 110, y_max: 70 };
    expect(dimensoesOrientadas(original, 6)).toEqual({ largura: 300, altura: 400 });
    expect(orientarCaixa(caixa, original, 1)).toEqual(caixa);
    // 6 = girar 90° no sentido horário: (x, y) → (A − y, x)
    expect(orientarCaixa(caixa, original, 6)).toEqual({ x_min: 230, y_min: 10, x_max: 280, y_max: 110 });
    // 8 = girar 90° anti-horário: (x, y) → (y, L − x)
    expect(orientarCaixa(caixa, original, 8)).toEqual({ x_min: 20, y_min: 290, x_max: 70, y_max: 390 });
    expect(orientarCaixa(caixa, original, 3)).toEqual({ x_min: 290, y_min: 230, x_max: 390, y_max: 280 });
  });
});

describe("datas", () => {
  it("converte o campo local em RFC 3339 com deslocamento explícito", () => {
    const valor = localParaRfc3339("2026-11-20T09:30");
    expect(valor).toMatch(/^2026-11-20T09:30:00[+-]\d{2}:\d{2}$/);
    expect(new Date(valor!).getTime()).toBe(new Date("2026-11-20T09:30").getTime());
    expect(localParaRfc3339("")).toBeNull();
  });

  it("mostra o horário civil do EXIF sem converter", () => {
    expect(formatarHorarioCivil("2026-01-01T21:30:00", "-03:00")).toBe("01/01/2026 21:30:00 (UTC-03:00)");
    expect(formatarHorarioCivil("2026-01-01T21:30:00")).toContain("fuso não informado");
  });
});

describe("cliente HTTP", () => {
  it("interpreta detalhe estruturado e texto", async () => {
    const estruturado = await interpretarErro(new Response(JSON.stringify({ detail: { codigo: "origem_nao_configurada", mensagem: "Consulta à origem não concluída.", identificador_requisicao: "abc" } }), { status: 503 }));
    expect([estruturado.estado, estruturado.codigo, estruturado.identificador]).toEqual([503, "origem_nao_configurada", "abc"]);
    const texto = await interpretarErro(new Response(JSON.stringify({ detail: "Operação exclusiva de administrador." }), { status: 403 }));
    expect(texto.message).toBe("Operação exclusiva de administrador.");
    const limite = await interpretarErro(new Response("{}", { status: 429, headers: { "Retry-After": "60" } }));
    expect(limite.tentarApos).toBe(60);
  });

  it("envia o token em memória e encerra a sessão em 401", async () => {
    const aoExpirar = vi.fn();
    registrarExpiracao(aoExpirar);
    definirToken("token-teste");
    const busca = vi.fn().mockResolvedValue(new Response(JSON.stringify({ detail: "Autenticação inválida ou expirada." }), { status: 401 }));
    vi.stubGlobal("fetch", busca);
    await expect(requisitar("/usuarios/eu")).rejects.toBeInstanceOf(ErroApi);
    expect(new Headers(busca.mock.calls[0][1].headers).get("Authorization")).toBe("Bearer token-teste");
    expect(aoExpirar).toHaveBeenCalledOnce();
    const requisicaoAntiga = requisitar("/usuarios/eu");
    definirToken("outra-sessao");
    await expect(requisicaoAntiga).rejects.toBeInstanceOf(ErroApi);
    expect(aoExpirar).toHaveBeenCalledOnce();
    expect(window.localStorage.length).toBe(0);
    vi.unstubAllGlobals();
    definirToken(null);
    registrarExpiracao(null);
  });
});

describe("sensores e envio", () => {
  const resposta = {
    inicio: "2026-11-20T00:00:00Z", fim: "2026-11-21T00:00:00Z", quantidade: 3, limite: 1000,
    campos_consultados: ["temperature", "humidity"], campos_ausentes: ["humidity"],
    unidades: { temperature: "°C", humidity: "%" }, unidades_confirmadas: true, origem: "simulada" as const,
    resolucao: "bruta" as const,
    identificador_requisicao: "x",
    leituras: [
      { instante: "2026-11-20T01:00:00Z", campo: "temperature", valor: 21.5, marcadores: { sensor_id: "s1" } },
      { instante: "2026-11-20T02:00:00Z", campo: "temperature", valor: null, marcadores: { sensor_id: "s1" } },
      { instante: "2026-11-20T03:00:00Z", campo: "temperature", valor: 22, marcadores: { sensor_id: "s,1" } },
    ],
  };

  it("separa séries sem inventar valores nulos e exporta CSV escapado", () => {
    const series = seriesPorCampo(resposta);
    expect(series.temperature.map((ponto) => ponto.valor)).toEqual([21.5, 22]);
    expect(series.humidity).toEqual([]);
    const csv = gerarCsv(resposta).split("\n");
    expect(csv[0]).toBe("instante_utc,campo,valor,unidade,marcadores");
    expect(csv[2]).toBe("2026-11-20T02:00:00Z,temperature,,°C,sensor_id=s1");
    expect(csv[3]).toContain('"sensor_id=s,1"');
  });

  it("identifica médias e a duração da janela no CSV agregado", () => {
    const csv = gerarCsv({ ...resposta, resolucao: "agregada", agregacao: { metodo: "media", janela_segundos: 60 } });
    expect(csv.split("\n")[0]).toBe("inicio_janela_utc,campo,media,unidade,janela_segundos,marcadores");
    expect(csv).toContain("temperature,21.5,°C,60,");
  });

  it("recusa no cliente formatos e tamanhos que a API recusaria", () => {
    expect(validarArquivo(new File(["x"], "a.gif", { type: "image/gif" }))).toMatch(/Formato/);
    expect(validarArquivo(new File([new Uint8Array(8 * 1024 * 1024 + 1)], "a.jpg", { type: "image/jpeg" }))).toMatch(/8 MiB/);
    expect(validarArquivo(new File([], "a.png", { type: "image/png" }))).toMatch(/vazio/);
    expect(validarArquivo(new File(["x"], "a.jpg", { type: "image/jpeg" }))).toBeNull();
  });
});
