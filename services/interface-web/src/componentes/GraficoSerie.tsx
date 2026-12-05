import { useEffect, useRef } from "react";
import { Activity, Droplets, Gauge, Maximize2, Minimize2, Radio, Thermometer } from "lucide-react";
import { LineChart } from "echarts/charts";
import { DataZoomComponent, GridComponent, MarkLineComponent, TooltipComponent } from "echarts/components";
import * as echarts from "echarts/core";
import { CanvasRenderer } from "echarts/renderers";
import { formatarInstante } from "../util/datas";
import { valorAmbiental } from "../util/monitoramento";
import { Botao, Vazio } from "./base";

echarts.use([LineChart, DataZoomComponent, GridComponent, TooltipComponent, MarkLineComponent, CanvasRenderer]);

export interface PontoSerie {
  instante: string;
  valor: number;
}

type IntervaloGrafico = { inicio: number; fim: number };
type Marca = { instante: string; rotulo: string };

const TEMAS = {
  temperature: { icone: Thermometer, cor: "#b45309", fundo: "#fef3c7" },
  humidity: { icone: Droplets, cor: "#0369a1", fundo: "#e0f2fe" },
  pressure: { icone: Gauge, cor: "#0f766e", fundo: "#ccfbf1" },
  rssi: { icone: Radio, cor: "#475569", fundo: "#f1f5f9" },
};
const TEMA_PADRAO = { icone: Activity, cor: "#475569", fundo: "#f1f5f9" };
// Amplitude mínima do eixo vertical, na unidade exibida (pressão já em hPa): o ruído de poucos centésimos
// não vira um "serrote" de altura total, e uma série estável aparece estável.
export const AMPLITUDE_MINIMA: Record<string, number> = { temperature: 2, humidity: 5, pressure: 2, rssi: 10 };
const SEM_MARCAS: Marca[] = [];
const numeros = new Intl.NumberFormat("pt-BR", { maximumFractionDigits: 2 });
const escala = new Intl.NumberFormat("pt-BR", { maximumFractionDigits: 3 });
const horaCurta = new Intl.DateTimeFormat("pt-BR", { hour: "2-digit", minute: "2-digit" });
const horaComSegundos = new Intl.DateTimeFormat("pt-BR", { hour: "2-digit", minute: "2-digit", second: "2-digit" });
const diaMes = new Intl.DateTimeFormat("pt-BR", { day: "2-digit", month: "2-digit" });

export function intervaloComDados(series: PontoSerie[][], periodo: IntervaloGrafico): IntervaloGrafico | null {
  let primeiro = Infinity;
  let ultimo = -Infinity;
  for (const serie of series) {
    for (const ponto of serie) {
      const instante = Date.parse(ponto.instante);
      if (instante >= periodo.inicio && instante <= periodo.fim) {
        primeiro = Math.min(primeiro, instante);
        ultimo = Math.max(ultimo, instante);
      }
    }
  }
  if (!Number.isFinite(primeiro)) return null;
  const margem = Math.max(15_000, (ultimo - primeiro) * 0.08);
  const inicio = Math.max(periodo.inicio, Math.floor(primeiro - margem));
  const fim = Math.min(periodo.fim, Math.ceil(ultimo + margem));
  return fim - inicio < (periodo.fim - periodo.inicio) * 0.75 ? { inicio, fim } : null;
}

function passoRedondo(bruto: number) {
  const potencia = 10 ** Math.floor(Math.log10(bruto));
  const fracao = bruto / potencia;
  const fator = [1, 2, 2.5, 5].find(candidato => fracao <= candidato + 1e-9) ?? 10;
  return Number((fator * potencia).toPrecision(12));
}

function casasDecimais(passo: number) {
  let casas = 0;
  while (casas < 12 && Math.abs(Math.round(passo * 10 ** casas) - passo * 10 ** casas) > 1e-6) casas++;
  return casas;
}

/** Limites "redondos" do eixo vertical: contêm todos os valores e têm pelo menos a amplitude mínima, centrados nos dados. */
export function limitesEixo(minimo: number, maximo: number, amplitudeMinima = 0) {
  if (!Number.isFinite(minimo) || !Number.isFinite(maximo) || maximo < minimo) return null;
  const centro = (minimo + maximo) / 2;
  const amplitude = Math.max(maximo - minimo, amplitudeMinima) || Math.abs(centro) * 0.1 || 1;
  const passo = passoRedondo(amplitude / 4);
  const casas = casasDecimais(passo);
  const arredondar = (valor: number) => Number(valor.toFixed(casas)) || 0;
  let inicio = arredondar(Math.floor((centro - amplitude / 2) / passo + 1e-9) * passo);
  let fim = arredondar(Math.ceil((centro + amplitude / 2) / passo - 1e-9) * passo);
  if (inicio > minimo) inicio = arredondar(inicio - passo);
  if (fim < maximo) fim = arredondar(fim + passo);
  return { inicio, fim, passo };
}

export function AlternarEnquadramento({ periodoInteiro, aoAlternar }: { periodoInteiro: boolean; aoAlternar: () => void }) {
  return (
    <div className="flex flex-wrap items-center gap-2">
      {!periodoInteiro && <span className="text-xs text-slate-600">Zoom nas leituras disponíveis</span>}
      <Botao type="button" onClick={aoAlternar}>
        {periodoInteiro ? <Minimize2 className="h-3.5 w-3.5" aria-hidden /> : <Maximize2 className="h-3.5 w-3.5" aria-hidden />}
        {periodoInteiro ? "Focar nas leituras" : "Mostrar período inteiro"}
      </Botao>
    </div>
  );
}

function pontosComLacunas(pontos: PontoSerie[], janelaSegundos?: number) {
  const amostras = pontos.map(({ instante, valor }) => [Date.parse(instante), valor] as const);
  const intervalos = amostras.slice(1).map(([instante], i) => instante - amostras[i][0])
    .filter(intervalo => intervalo > 0).sort((a, b) => a - b);
  const maximo = janelaSegundos ? janelaSegundos * 1500
    : intervalos.length >= 3 ? Math.max(1000, intervalos[Math.floor((intervalos.length - 1) / 2)] * 4) : Infinity;
  const serie: [number, number | null][] = [];
  for (const [i, [instante, valor]] of amostras.entries()) {
    if (i > 0 && instante - amostras[i - 1][0] > maximo) {
      serie.push([(instante + amostras[i - 1][0]) / 2, null]);
    }
    serie.push([instante, valor]);
  }
  return serie;
}

interface Propriedades {
  campo: string;
  titulo: string;
  unidade: string | null;
  pontos: PontoSerie[];
  intervalo: IntervaloGrafico;
  janelaSegundos?: number;
  marcas?: Marca[];
}

function GraficoSerie({ titulo, unidade, pontos, intervalo, janelaSegundos, marcas = SEM_MARCAS, cor, amplitudeMinima }:
  Omit<Propriedades, "campo"> & { cor: string; amplitudeMinima?: number }) {
  const elemento = useRef<HTMLDivElement | null>(null);
  const instancia = useRef<echarts.EChartsType | null>(null);
  const { inicio, fim } = intervalo;

  useEffect(() => {
    const div = elemento.current;
    if (!div) return;
    const grafico = echarts.init(div, undefined, { renderer: "canvas" });
    instancia.current = grafico;
    grafico.setOption({
      animation: false,
      grid: { left: 8, right: 13, top: 9, bottom: 47, containLabel: true },
      xAxis: { type: "time" },
      yAxis: { type: "value" },
      dataZoom: [
        { type: "inside", xAxisIndex: 0, filterMode: "none", zoomOnMouseWheel: "ctrl", moveOnMouseWheel: false },
        { type: "slider", xAxisIndex: 0, filterMode: "none", height: 12, bottom: 11, left: 64, right: 16,
          showDataShadow: false, showDetail: false, borderColor: "#e2e8f0", backgroundColor: "#f1f5f9",
          fillerColor: "#cbd5e1" },
      ],
    });
    const observador = new ResizeObserver(() => grafico.resize());
    observador.observe(div);
    return () => {
      observador.disconnect();
      grafico.dispose();
      instancia.current = null;
    };
  }, []);

  useEffect(() => {
    const formatoTempo = fim - inicio > 24 * 3600_000 ? diaMes
      : fim - inicio <= 120_000 ? horaComSegundos : horaCurta;
    const valores = pontos.map(ponto => ponto.valor);
    const eixo = limitesEixo(Math.min(...valores), Math.max(...valores), amplitudeMinima);
    instancia.current?.setOption({
      tooltip: {
        trigger: "axis", confine: true, backgroundColor: "#0f172a", borderWidth: 0,
        textStyle: { color: "#f8fafc", fontSize: 12 },
        axisPointer: { type: "line", lineStyle: { color: cor, type: "dashed" } },
        formatter: (itens: { value: [number, number | null] }[]) => {
          const medida = itens.find(item => item.value[1] !== null);
          if (!medida) return "";
          const [instante, valor] = medida.value;
          const sufixo = unidade ? ` ${unidade}` : "";
          return `${formatarInstante(new Date(instante).toISOString())}<br/><b>${numeros.format(valor!)}${sufixo}</b>`;
        },
      },
      xAxis: {
        type: "time", min: inicio, max: fim, splitNumber: 4,
        axisLabel: { color: "#475569", fontSize: 11, hideOverlap: true, showMinLabel: false,
          showMaxLabel: false, formatter: (valor: number) => formatoTempo.format(valor) },
        axisTick: { show: false },
        axisLine: { lineStyle: { color: "#cbd5e1" } },
      },
      yAxis: {
        type: "value", scale: true, splitNumber: 4,
        min: eixo?.inicio ?? "dataMin", max: eixo?.fim ?? "dataMax", interval: eixo?.passo,
        axisLabel: { color: "#475569", fontSize: 11, formatter: (valor: number) => escala.format(valor) },
        splitLine: { lineStyle: { color: "#e2e8f0", type: "dashed" } },
      },
      series: [{
        name: titulo, type: "line", showSymbol: true, symbolSize: pontos.length <= 90 ? 5 : 2, symbol: "circle",
        connectNulls: false, smooth: false, lineStyle: { width: 2, color: cor }, itemStyle: { color: cor },
        areaStyle: { color: new echarts.graphic.LinearGradient(0, 0, 0, 1, [
          { offset: 0, color: `${cor}25` }, { offset: 1, color: `${cor}04` },
        ]) },
        data: pontosComLacunas(pontos, janelaSegundos),
        markLine: {
          symbol: "none", silent: true, label: { show: false },
          lineStyle: { color: "#c2410c", type: "dashed", width: 1, opacity: 0.55 },
          data: marcas.map(({ rotulo, instante }) => ({ name: rotulo, xAxis: Date.parse(instante) })),
        },
      }],
    });
  }, [cor, titulo, unidade, pontos, inicio, fim, janelaSegundos, marcas, amplitudeMinima]);

  return <div ref={elemento} role="img" aria-label={`Gráfico de ${titulo}`} className="h-56 w-full" />;
}

export function serieParaExibicao(campo: string, unidade: string | null, pontos: PontoSerie[]) {
  const exibicao = valorAmbiental(campo, 0, unidade);
  return { unidade: exibicao.unidade, pontos: campo === "pressure" && unidade === "Pa" ? pontos.map(ponto => ({ ...ponto, valor: valorAmbiental(campo, ponto.valor, unidade).valor })) : pontos };
}

export function CartaoSerie({ campo, titulo, unidade: unidadeOrigem, pontos: pontosOrigem, intervalo, janelaSegundos, marcas,
  mensagemVazia, chaveVisao }: Propriedades & { mensagemVazia: string; chaveVisao?: string }) {
  const { unidade, pontos } = serieParaExibicao(campo, unidadeOrigem, pontosOrigem);
  const tema = TEMAS[campo as keyof typeof TEMAS] ?? TEMA_PADRAO;
  const Icone = tema.icone;
  const ultima = pontos[pontos.length - 1];
  const minimo = ultima ? Math.min(...pontos.map(ponto => ponto.valor)) : null;
  const maximo = ultima ? Math.max(...pontos.map(ponto => ponto.valor)) : null;
  return (
    <section className="min-w-0 overflow-hidden rounded-xl border border-t-2 border-slate-200 bg-white shadow-sm"
      style={{ borderTopColor: tema.cor }}>
      <div className="px-4 pb-1 pt-4">
        <div className="flex items-center gap-2.5">
          <span className="grid h-8 w-8 shrink-0 place-items-center rounded-lg"
            style={{ color: tema.cor, backgroundColor: tema.fundo }}>
            <Icone className="h-4 w-4" aria-hidden />
          </span>
          <h2 className="text-sm font-semibold text-slate-800">{titulo}{unidade ? ` (${unidade})` : ""}</h2>
        </div>
        {ultima && <div className="mt-3 flex flex-wrap items-end justify-between gap-2">
          <div>
            <div className="text-xs font-medium text-slate-600">{janelaSegundos ? "Média mais recente" : "Última leitura"}</div>
            <div className="text-2xl font-semibold tracking-tight text-slate-900 tabular-nums">
              {numeros.format(ultima.valor)}{unidade && <span className="ml-1 text-sm font-medium text-slate-600">{unidade}</span>}
            </div>
          </div>
          <time className="pb-1 text-xs font-medium tabular-nums text-slate-600" dateTime={ultima.instante}
            title={formatarInstante(ultima.instante)}>{horaComSegundos.format(Date.parse(ultima.instante))}</time>
        </div>}
      </div>
      {ultima ? <>
        <div className="px-1.5">
          <GraficoSerie key={chaveVisao} titulo={titulo} unidade={unidade} pontos={pontos} intervalo={intervalo}
            janelaSegundos={janelaSegundos} marcas={marcas} cor={tema.cor} amplitudeMinima={AMPLITUDE_MINIMA[campo]} />
        </div>
        <div className="flex flex-wrap justify-between gap-x-3 gap-y-1 border-t border-slate-100 px-4 py-2.5 text-xs text-slate-600">
          <span>{pontos.length} {pontos.length === 1 ? "ponto" : "pontos"}</span>
          {minimo !== null && maximo !== null && <span className="tabular-nums">
            Mín. {numeros.format(minimo)} <span className="px-1 text-slate-400">·</span> Máx. {numeros.format(maximo)}
          </span>}
        </div>
      </> : <div className="px-4 py-3"><Vazio titulo={mensagemVazia} /></div>}
    </section>
  );
}
