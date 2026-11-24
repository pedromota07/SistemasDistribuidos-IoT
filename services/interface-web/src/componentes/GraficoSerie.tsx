import { useEffect, useRef } from "react";
import { LineChart, ScatterChart } from "echarts/charts";
import { DataZoomComponent, GridComponent, MarkLineComponent, TooltipComponent } from "echarts/components";
import * as echarts from "echarts/core";
import { CanvasRenderer } from "echarts/renderers";
import { formatarInstante } from "../util/datas";

echarts.use([LineChart, ScatterChart, GridComponent, TooltipComponent, DataZoomComponent, MarkLineComponent, CanvasRenderer]);

export interface PontoSerie {
  instante: string;
  valor: number;
}

interface Propriedades {
  titulo: string;
  unidade: string | null;
  pontos: PontoSerie[];
  inicio: string;
  fim: string;
  marcas?: { instante: string; rotulo: string }[];
}

// Pontos ligados apenas entre medições reais: nenhum valor é interpolado ou suavizado.
export function GraficoSerie({ titulo, unidade, pontos, inicio, fim, marcas = [] }: Propriedades) {
  const elemento = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    if (!elemento.current) return undefined;
    const grafico = echarts.init(elemento.current, undefined, { renderer: "canvas" });
    grafico.setOption({
      animation: false,
      grid: { left: 56, right: 16, top: 16, bottom: 56 },
      tooltip: {
        trigger: "axis",
        formatter: (itens: { value: [number, number] }[]) => {
          const [instante, valor] = itens[0].value;
          return `${formatarInstante(new Date(instante).toISOString())}<br/><b>${valor}${unidade ? ` ${unidade}` : ""}</b>`;
        },
      },
      xAxis: {
        type: "time", min: new Date(inicio).getTime(), max: new Date(fim).getTime(),
        axisLabel: { color: "#475569", fontSize: 11, hideOverlap: true },
        axisLine: { lineStyle: { color: "#cbd5e1" } },
      },
      yAxis: {
        type: "value", scale: true, name: unidade ?? "", nameTextStyle: { color: "#64748b", fontSize: 11 },
        axisLabel: { color: "#475569", fontSize: 11 }, splitLine: { lineStyle: { color: "#e2e8f0" } },
      },
      dataZoom: [{ type: "inside" }, { type: "slider", height: 18, bottom: 8 }],
      series: [{
        name: titulo, type: "line", showSymbol: pontos.length <= 200, symbolSize: 4, connectNulls: false,
        smooth: false, lineStyle: { width: 1.5, color: "#1d4f73" }, itemStyle: { color: "#1d4f73" },
        data: pontos.map((ponto) => [new Date(ponto.instante).getTime(), ponto.valor]),
        markLine: marcas.length ? {
          symbol: "none", silent: true, label: { formatter: "{b}", fontSize: 10, color: "#7c2d12" },
          lineStyle: { color: "#c2410c", type: "dashed" },
          data: marcas.map((marca) => ({ name: marca.rotulo, xAxis: new Date(marca.instante).getTime() })),
        } : undefined,
      }],
    });
    const observador = new ResizeObserver(() => grafico.resize());
    observador.observe(elemento.current);
    return () => {
      observador.disconnect();
      grafico.dispose();
    };
  }, [titulo, unidade, pontos, inicio, fim, marcas]);

  return <div ref={elemento} role="img" aria-label={`Gráfico de ${titulo}`} className="h-64 w-full" />;
}
