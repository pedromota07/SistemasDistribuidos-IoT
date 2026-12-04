import { Download, Maximize2, Minimize2 } from "lucide-react";
import { useMemo, useState } from "react";
import { ErroApi } from "../api/cliente";
import { useLeiturasSensores } from "../api/consultas";
import type { LeituraSensor, RespostaSensores } from "../api/tipos";
import { Aviso, Botao, Cabecalho, Carregando, FalhaConsulta, Secao, Selecao, Vazio } from "../componentes/base";
import { CartaoSerie, intervaloComDados, type PontoSerie } from "../componentes/GraficoSerie";
import { camposParaExibicao } from "../util/monitoramento";
import { AlertaTemperatura } from "../componentes/MonitoramentoAmbiental";
import { SeletorPeriodo, type Periodo } from "../componentes/SeletorPeriodo";
import { formatarInstante, formatarRelativo, localParaRfc3339, periodoRecente } from "../util/datas";
import { CAMPO_SENSOR, ORIGEM_SENSORES, descreverCodigo } from "../util/rotulos";

const TAMANHO_PAGINA_TABELA = 50;
const JANELA_INICIAL_HORAS = 0.25;

export function seriesPorCampo(resposta: RespostaSensores) {
  const series: Record<string, PontoSerie[]> = Object.fromEntries(resposta.campos_consultados.map((campo) => [campo, []]));
  for (const leitura of resposta.leituras) {
    if (leitura.valor !== null && leitura.valor !== undefined && Number.isFinite(leitura.valor) && series[leitura.campo]) {
      series[leitura.campo].push({ instante: leitura.instante, valor: Number(leitura.valor) });
    }
  }
  for (const pontos of Object.values(series)) pontos.sort((a, b) => Date.parse(a.instante) - Date.parse(b.instante));
  return series;
}

function textoMarcadores(marcadores: LeituraSensor["marcadores"]) {
  return Object.entries(marcadores).map(([chave, valor]) => `${chave}=${valor ?? "∅"}`).join(", ");
}

export function gerarCsv(resposta: RespostaSensores) {
  const escapar = (valor: string) => (/[",\n;]/.test(valor) ? `"${valor.replace(/"/g, '""')}"` : valor);
  const janela = resposta.agregacao?.janela_segundos;
  const linhas = [janela ? "inicio_janela_utc,campo,media,unidade,janela_segundos,marcadores"
    : "instante_utc,campo,valor,unidade,marcadores"];
  for (const leitura of resposta.leituras) {
    linhas.push([leitura.instante, leitura.campo, leitura.valor === null ? "" : String(leitura.valor),
      resposta.unidades[leitura.campo] ?? "", ...(janela ? [janela] : []),
      textoMarcadores(leitura.marcadores)].map((valor) => escapar(String(valor))).join(","));
  }
  return linhas.join("\n");
}

function baixarCsv(resposta: RespostaSensores) {
  const url = URL.createObjectURL(new Blob([gerarCsv(resposta)], { type: "text/csv;charset=utf-8" }));
  const ancora = document.createElement("a");
  ancora.href = url;
  ancora.download = `leituras_${resposta.resolucao ?? "bruta"}_${resposta.inicio}_${resposta.fim}.csv`.replace(/[:]/g, "-");
  ancora.click();
  URL.revokeObjectURL(url);
}

export function Sensores() {
  const [inicial] = useState(() => periodoRecente(JANELA_INICIAL_HORAS));
  const [periodo, definirPeriodo] = useState<Periodo>({ inicio: localParaRfc3339(inicial.inicio)!, fim: localParaRfc3339(inicial.fim)! });
  const [horasRecentes, definirHorasRecentes] = useState<number | null>(JANELA_INICIAL_HORAS);
  const [atualizar, definirAtualizar] = useState<number | false>(5000);
  const [resolucao, definirResolucao] = useState<"auto" | "bruta" | "agregada">("auto");
  const [campoTabela, definirCampoTabela] = useState("");
  const [pagina, definirPagina] = useState(0);
  const [periodoInteiro, definirPeriodoInteiro] = useState(false);
  const consulta = useLeiturasSensores(periodo.inicio, periodo.fim, atualizar, horasRecentes, resolucao);
  const dados = consulta.data;
  const series = useMemo(() => (dados ? seriesPorCampo(dados) : {}), [dados]);
  const intervalo = useMemo(() => {
    if (!dados) return null;
    const total = { inicio: Date.parse(dados.inicio), fim: Date.parse(dados.fim) };
    return { total, foco: intervaloComDados(Object.values(series), total) };
  }, [dados, series]);
  const leiturasTabela = useMemo(
    () => (dados?.leituras ?? []).filter((leitura) => !campoTabela || leitura.campo === campoTabela).slice().reverse(),
    [dados, campoTabela],
  );

  return (
    <>
      <Cabecalho titulo="Sensores" descricao="Acompanhe os valores e a evolução de cada sensor no período selecionado." />
      <Secao className="mb-4">
        <SeletorPeriodo inicial={inicial} aoAplicar={(novo, horas) => {
          definirPeriodo(novo); definirHorasRecentes(horas); definirPagina(0); definirPeriodoInteiro(false);
        }} />
        <div className="mt-3 flex flex-wrap items-center gap-2 text-sm">
          <label className="flex items-center gap-2">
            <span className="text-slate-600">Atualização</span>
            <Selecao value={String(atualizar)} onChange={(e) => definirAtualizar(e.target.value === "false" ? false : Number(e.target.value))}>
              <option value="false">Manual</option>
              <option value="5000">A cada 5 s</option>
              <option value="60000">A cada 1 min</option>
              <option value="300000">A cada 5 min</option>
            </Selecao>
          </label>
          <label className="flex items-center gap-2">
            <span className="text-slate-600">Resolução</span>
            <Selecao value={resolucao} onChange={(e) => {
              definirResolucao(e.target.value as typeof resolucao); definirPagina(0);
            }}>
              <option value="auto">Automática</option>
              <option value="bruta">Leituras brutas</option>
              <option value="agregada">Médias por janela</option>
            </Selecao>
          </label>
          {horasRecentes !== null && <span className="text-xs text-slate-600">
            Janela móvel · {horasRecentes < 1 ? `${horasRecentes * 60} min` : `${horasRecentes} h`}
          </span>}
          <Botao type="button" variante="fantasma" onClick={() => consulta.refetch({ cancelRefetch: false })}
            carregando={consulta.isFetching}>Atualizar agora</Botao>
        </div>
      </Secao>

      {consulta.isPending && <Carregando texto="Consultando a origem dos sensores…" />}
      {consulta.isError && (
        <FalhaConsulta erro={consulta.error}
          descricao={(erro: ErroApi) => descreverCodigo(erro.codigo) ?? (erro.estado === 422 ? "Datas ou intervalo inválidos." : null)} />
      )}

      {dados && intervalo && (
        <>
          <div className="mb-3 flex flex-wrap items-center justify-between gap-2">
            <div className="flex flex-wrap items-center gap-x-3 gap-y-1.5 text-sm text-slate-700">
              <span className="font-semibold">{ORIGEM_SENSORES[dados.origem ?? "remota"] ?? dados.origem}</span>
              <span className="rounded-full bg-slate-200/80 px-2.5 py-1 text-xs font-medium">
                {dados.agregacao ? `Médias por janela de ${dados.agregacao.janela_segundos} s` : "Leituras brutas"}
              </span>

              <span className="text-xs text-slate-600">Consultado {formatarRelativo(new Date(consulta.dataUpdatedAt).toISOString())}</span>
            </div>
            {intervalo.foco && <div className="flex flex-wrap items-center gap-2">
              {!periodoInteiro && <span className="text-xs text-slate-600">Zoom nas leituras disponíveis</span>}
              <Botao type="button" onClick={() => definirPeriodoInteiro(!periodoInteiro)}>
                {periodoInteiro ? <Minimize2 className="h-3.5 w-3.5" aria-hidden /> : <Maximize2 className="h-3.5 w-3.5" aria-hidden />}
                {periodoInteiro ? "Focar nas leituras" : "Mostrar período inteiro"}
              </Botao>
            </div>}
          </div>
          {!consulta.isError && <div className="mb-3"><AlertaTemperatura dados={dados} historico={horasRecentes === null} /></div>}
          {dados.agregacao && <p className="mb-3 text-xs text-slate-600">As médias não disparam alerta de temperatura. Consulte leituras brutas ou a visão geral.</p>}
          {dados.quantidade === 0 ? (
            <Secao><Vazio titulo="Sem dados no período" detalhe="A origem respondeu sem medições para o intervalo consultado." /></Secao>
          ) : (
            <div className="grid gap-4 [grid-template-columns:repeat(auto-fit,minmax(min(100%,20rem),1fr))]">
              {camposParaExibicao(dados).map((campo) => (
                <CartaoSerie key={campo} campo={campo} titulo={CAMPO_SENSOR[campo] ?? campo} unidade={dados.unidades[campo] ?? null}
                  pontos={series[campo]} intervalo={(!periodoInteiro && intervalo.foco) || intervalo.total}
                  janelaSegundos={dados.agregacao?.janela_segundos}
                  chaveVisao={`${periodo.inicio}:${periodo.fim}:${resolucao}:${periodoInteiro}`}
                  mensagemVazia={dados.campos_ausentes.includes(campo) ? "Campo ausente no período" : "Sem valores numéricos"} />
              ))}
            </div>
          )}
          {dados.quantidade > 0 && (
            <Secao titulo="Leituras" className="mt-4" acoes={(
              <>
                <Selecao aria-label="Filtrar campo" value={campoTabela} onChange={(e) => { definirCampoTabela(e.target.value); definirPagina(0); }}>
                  <option value="">Todos os campos</option>
                  {camposParaExibicao(dados).map((campo) => <option key={campo} value={campo}>{CAMPO_SENSOR[campo] ?? campo}</option>)}
                </Selecao>
                <Botao type="button" onClick={() => baixarCsv(dados)}><Download aria-hidden className="h-4 w-4" /> CSV</Botao>
              </>
            )}>
              <div className="overflow-x-auto">
                <table className="w-full min-w-[640px] text-sm">
                  <thead className="text-left text-xs uppercase tracking-wide text-slate-500">
                    <tr><th className="pb-2 font-medium">{dados.agregacao ? "Início da janela" : "Instante"}</th><th className="pb-2 font-medium">Campo</th><th className="pb-2 text-right font-medium">{dados.agregacao ? "Média" : "Valor"}</th><th className="pb-2 pl-4 font-medium">Marcadores</th></tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {leiturasTabela.slice(pagina * TAMANHO_PAGINA_TABELA, (pagina + 1) * TAMANHO_PAGINA_TABELA).map((leitura, indice) => (
                      <tr key={`${leitura.instante}-${leitura.campo}-${indice}`}>
                        <td className="py-1 text-xs" title={leitura.instante}>{formatarInstante(leitura.instante)}</td>
                        <td className="py-1">{CAMPO_SENSOR[leitura.campo] ?? leitura.campo}</td>
                        <td className="py-1 text-right tabular-nums">{leitura.valor ?? "—"}{leitura.valor !== null && dados.unidades[leitura.campo] ? ` ${dados.unidades[leitura.campo]}` : ""}</td>
                        <td className="py-1 pl-4 font-mono text-xs text-slate-500">{textoMarcadores(leitura.marcadores)}</td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
              <div className="mt-3 flex items-center justify-between text-xs text-slate-600">
                <span>{leiturasTabela.length} leituras · página {pagina + 1} de {Math.max(1, Math.ceil(leiturasTabela.length / TAMANHO_PAGINA_TABELA))}</span>
                <div className="flex gap-2">
                  <Botao type="button" disabled={pagina === 0} onClick={() => definirPagina(pagina - 1)}>Anterior</Botao>
                  <Botao type="button" disabled={(pagina + 1) * TAMANHO_PAGINA_TABELA >= leiturasTabela.length} onClick={() => definirPagina(pagina + 1)}>Próxima</Botao>
                </div>
              </div>
            </Secao>
          )}
          {!dados.agregacao && dados.quantidade >= dados.limite && (
            <div className="mt-4"><Aviso tom="atencao" titulo="Limite de leituras atingido">Reduza o intervalo para ver todas as medições.</Aviso></div>
          )}
          <details className="mt-3 text-xs text-slate-600">
            <summary className="w-fit cursor-pointer font-medium">Detalhes da consulta</summary>
            {!dados.unidades_confirmadas && <p>Unidades não confirmadas; alerta indisponível.</p>}
            <p className="mt-1 break-words">Período UTC {dados.inicio} → {dados.fim}</p>
            <p>{dados.quantidade} pontos · limite {dados.limite} · req {dados.identificador_requisicao.slice(0, 8)}</p>
          </details>
        </>
      )}
    </>
  );
}
