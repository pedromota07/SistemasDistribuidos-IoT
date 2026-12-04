import { describe, expect, it } from "vitest";
import { render, screen } from "@testing-library/react";
import type { RespostaSensores } from "../src/api/tipos";
import { AlertaTemperatura } from "../src/componentes/MonitoramentoAmbiental";
import { alertaTemperatura, ultimaLeitura, valorAmbiental } from "../src/util/monitoramento";

function resposta(valor: number, extra: Partial<RespostaSensores> = {}): RespostaSensores {
  return {
    inicio: "2026-12-04T01:00:00Z", fim: "2026-12-04T01:15:00Z",
    leituras: [
      { campo: "temperature", valor, instante: "2026-12-04T01:14:00Z", marcadores: {} },
      { campo: "temperature", valor: 99, instante: "2026-12-04T01:01:00Z", marcadores: {} },
    ],
    quantidade: 2, limite: 1000, campos_consultados: ["temperature"], campos_ausentes: [],
    unidades: { temperature: "°C" }, unidades_confirmadas: true, origem: "simulada",
    identificador_requisicao: "teste", ...extra,
  };
}

describe("monitoramento ambiental", () => {
  it("usa a leitura cronologicamente mais recente e não o máximo histórico", () => {
    expect(ultimaLeitura(resposta(30), "temperature")?.valor).toBe(30);
    expect(alertaTemperatura(resposta(30))).toBeNull();
    expect(alertaTemperatura(resposta(50))).toBeNull();
    expect(alertaTemperatura(resposta(50.01))?.valor).toBe(50.01);
  });
  it("não avalia médias, unidades desconhecidas ou ausência de leitura", () => {
    expect(alertaTemperatura(resposta(60, { unidades_confirmadas: false }))).toBeNull();
    expect(alertaTemperatura(resposta(60, { unidades: { temperature: "F" } }))).toBeNull();
    expect(alertaTemperatura(resposta(60, { leituras: [] }))).toBeNull();
    expect(alertaTemperatura(resposta(60, { agregacao: { janela_segundos: 60 } } as Partial<RespostaSensores>))).toBeNull();
  });
  it("alerta visual identifica a leitura simulada e o limite", () => {
    render(<AlertaTemperatura dados={resposta(51)} />);
    expect(screen.getByRole("alert")).toHaveTextContent("51 °C");
    expect(screen.getByRole("alert")).toHaveTextContent("50 °C");
    expect(screen.getByRole("alert")).toHaveTextContent("Dados simulados");
  });
  it("pressão convertida apenas na apresentação", () => {
    expect(valorAmbiental("pressure", 101325, "Pa")).toEqual({ valor: 1013.25, unidade: "hPa" });
    expect(valorAmbiental("pressure", 1013, "hPa")).toEqual({ valor: 1013, unidade: "hPa" });
  });
});
