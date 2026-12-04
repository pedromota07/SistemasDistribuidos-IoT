// Etapa 3: apresentação da associação ambiental persistida e dos estados de sincronização.
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, within } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { AssociacaoAmbiental as Dados } from "../src/api/tipos";
import { AssociacaoAmbiental } from "../src/componentes/AssociacaoAmbiental";
import { rotuloSincronizacao } from "../src/util/rotulos";

const FOTO = "44444444-4444-4444-4444-444444444444";

function dados(extra: Partial<Dados> = {}): Dados {
  return {
    foto_id: FOTO,
    politica: { versao: "assoc-v1-t600-nav", tolerancia_segundos: 600, correlacionar_horario_navegador: true, espera_estabilizacao_segundos: 60 },
    horario: { fonte_horario: "navegador_declarado", utilizavel: true, instante_referencia: "2026-12-02T23:07:05.071Z",
               confiabilidade: "declarado_navegador", motivo: null, enviada_em: "2026-12-02T23:07:10Z" },
    sincronizacao: { versao_politica: "assoc-v1-t600-nav", estado: "sincronizado", tentativas: 1, erro_codigo: null,
                     proxima_execucao: "2026-12-02T23:18:05Z", calculado_em: "2026-12-02T23:18:06Z",
                     sincronizado_em: "2026-12-02T23:18:06Z", criado_em: "2026-12-02T23:07:10Z", destino_configurado: true },
    associacao: {
      versao_politica: "assoc-v1-t600-nav", regra: "r", tolerancia_segundos: 600,
      foto: { foto_id: FOTO, sha256: "a".repeat(64), referencia: `/api/fotografias/${FOTO}`, fonte_horario: "navegador_declarado", enviada_em: "2026-12-02T23:07:10Z" },
      horario: { utilizavel: true, instante_referencia: "2026-12-02T23:07:05.071Z", confiabilidade: "declarado_navegador", motivo: null },
      estado: "associada", origem_leituras: "remota",
      grandezas: {
        temperatura: { estado: "correspondencia_encontrada", campo: "temperature", sensor_id: "sensor-01", unidade: "C",
                       instante_leitura: "2026-12-02T23:07:19.705Z", valor: 23.47, diferenca_segundos: 14.634 },
        umidade: { estado: "correspondencia_encontrada", campo: "humidity", sensor_id: "sensor-01", unidade: null,
                   instante_leitura: "2026-12-02T23:07:19.705Z", valor: 59.64, diferenca_segundos: 14.634 },
        pressao: { estado: "sem_leitura_na_tolerancia", campo: "pressure" },
      },
      instante_ponto: "2026-12-02T23:07:05.071Z", base_instante_ponto: "captura",
    },
    persistencia_influx: { verificacao: "confirmada", codigo: null },
    versoes_anteriores: [],
    ...extra,
  };
}

function montar(corpo: Dados, armazenada = true) {
  const chamadas: URL[] = [];
  vi.stubGlobal("fetch", vi.fn(async (entrada: string) => {
    const url = new URL(entrada, "http://localhost");
    chamadas.push(url);
    return new Response(JSON.stringify(corpo), { status: 200, headers: { "Content-Type": "application/json" } });
  }));
  render(
    <QueryClientProvider client={new QueryClient({ defaultOptions: { queries: { retry: false } } })}>
      <MemoryRouter><AssociacaoAmbiental fotoId={FOTO} armazenada={armazenada} /></MemoryRouter>
    </QueryClientProvider>,
  );
  return chamadas;
}

afterEach(() => vi.unstubAllGlobals());

describe("associação ambiental na fotografia", () => {
  it("mostra leituras associadas com valor, unidade da leitura, sensor, instante e diferença", async () => {
    const chamadas = montar(dados());
    const tabela = await screen.findByRole("table");
    const linhas = within(tabela).getAllByRole("row");
    expect(linhas[1]).toHaveTextContent("Temperatura");
    expect(linhas[1]).toHaveTextContent("23,47 C");             // unidade exatamente como na tag
    expect(linhas[1]).toHaveTextContent("sensor-01");
    expect(linhas[1]).toHaveTextContent("depois da captura");
    expect(linhas[2]).toHaveTextContent("59,64 (unidade não informada)");
    expect(linhas[3]).toHaveTextContent("Sem leitura na tolerância");
    expect(linhas[3]).not.toHaveTextContent("Pa");
    expect(screen.getByText("Sincronizado")).toBeInTheDocument();
    expect(screen.getByText("Confirmada no InfluxDB")).toBeInTheDocument();
    expect(screen.getByText("Declarado pelo navegador")).toBeInTheDocument();
    expect(chamadas[0].pathname).toBe(`/api/fotografias/${FOTO}/associacao-ambiental`);
    expect(chamadas[0].searchParams.get("verificar_influx")).toBe("true");
  });

  it("horário não utilizável: sem valores inventados", async () => {
    const base = dados();
    montar(dados({
      horario: { ...base.horario, utilizavel: false, instante_referencia: null, confiabilidade: null, motivo: "horario_ausente", fonte_horario: "ausente" },
      associacao: { ...base.associacao!, estado: "horario_nao_utilizavel", origem_leituras: null, grandezas: {
        temperatura: { estado: "horario_nao_utilizavel", campo: "temperature" },
        umidade: { estado: "horario_nao_utilizavel", campo: "humidity" },
        pressao: { estado: "horario_nao_utilizavel", campo: "pressure" } } },
    }));
    expect(await screen.findByText("Sem horário de captura.")).toBeInTheDocument();
    expect(screen.getAllByText("Horário não utilizável")).toHaveLength(3);
    expect(screen.queryByText(/sensor-01/)).not.toBeInTheDocument();
  });

  it("pendente aguardando leituras, falha do InfluxDB e destino não configurado", async () => {
    const base = dados();
    montar(dados({ associacao: null, persistencia_influx: { verificacao: "sem_snapshot", codigo: null },
      sincronizacao: { ...base.sincronizacao, estado: "pendente", calculado_em: null, sincronizado_em: null } }));
    expect(await screen.findByText("Aguardando leituras")).toBeInTheDocument();
    expect(screen.getByText(/Associação calculada após/)).toBeInTheDocument();
    expect(rotuloSincronizacao("pendente", "destino_indisponivel").texto).toBe("InfluxDB de metadados indisponível");
    expect(rotuloSincronizacao("pendente", "destino_nao_configurado").texto).toBe("Destino InfluxDB não configurado");
    expect(rotuloSincronizacao("pendente", "sensores_origem_indisponivel").texto).toBe("Sensores indisponíveis");
    expect(rotuloSincronizacao("erro", "fotografia_nao_armazenada").texto).toBe("Falha de sincronização");
    expect(rotuloSincronizacao("pendente", null).texto).toBe("Sincronização pendente");
  });

  it("falha de gravação mantém associação calculada e informa o motivo", async () => {
    const base = dados();
    montar(dados({ persistencia_influx: { verificacao: "indisponivel", codigo: "destino_indisponivel" },
      sincronizacao: { ...base.sincronizacao, estado: "pendente", erro_codigo: "destino_indisponivel", sincronizado_em: null } }));
    expect(await screen.findByText("InfluxDB de metadados indisponível")).toBeInTheDocument();
    expect(screen.getByText("InfluxDB indisponível")).toBeInTheDocument();
    expect(screen.getByText("Próxima tentativa")).toBeInTheDocument();
    expect(screen.getByRole("table")).toHaveTextContent("23,47 C");
  });

  it("não consulta enquanto a foto não está armazenada", () => {
    const chamadas = montar(dados(), false);
    expect(screen.getByText("Disponível após o armazenamento da fotografia.")).toBeInTheDocument();
    expect(chamadas).toHaveLength(0);
  });
});
