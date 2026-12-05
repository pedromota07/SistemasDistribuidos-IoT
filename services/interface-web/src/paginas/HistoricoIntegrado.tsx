import { useMemo, useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { useHistoricoIntegrado } from "../api/consultas";
import type { HistoricoIntegrado as Dados } from "../api/tipos";
import { Aviso, Cabecalho, Carregando, FalhaConsulta, Rotulo, Secao, Selecao, Selo, Vazio } from "../componentes/base";
import { AlternarEnquadramento, CartaoSerie, intervaloComDados } from "../componentes/GraficoSerie";
import { MiniaturaProtegida } from "../componentes/ImagemProtegida";
import { SeletorPeriodo, type Periodo } from "../componentes/SeletorPeriodo";
import { camposParaExibicao, formatarValorAmbiental } from "../util/monitoramento";
import { seriesPorCampo } from "./Sensores";
import { formatarDiferenca, formatarInstante, localParaRfc3339, periodoRecente } from "../util/datas";
import { CAMPO_SENSOR, ESTADO_ANALISE, FONTE_HORARIO, ORIGEM_SENSORES, aguardandoLeituras, descreverCodigo, rotuloSincronizacao } from "../util/rotulos";
import type { ItemFotografia } from "../api/tipos";

// Instante usado na correlação: EXIF com fuso ou, identificado, o declarado pelo navegador.
function instanteCaptura(foto: ItemFotografia) {
  return foto.capturada_em_utc ?? (foto.fonte_horario === "navegador_declarado" ? foto.captura_declarada_utc ?? null : null);
}

const TOLERANCIAS = [60, 300, 600, 1800, 3600];

function EstadoSensores({ sensores }: { sensores: Dados["sensores"] }) {
  if (sensores.estado === "disponivel") {
    return <div className="text-sm">
      <span>Origem: <b>{ORIGEM_SENSORES[sensores.origem ?? ""] ?? sensores.origem}</b></span>
      {sensores.consulta?.agregacao && <details className="mt-1 text-xs text-slate-600"><summary>Detalhes da série</summary>Médias por janela de {sensores.consulta.agregacao.janela_segundos} s. A tabela usa leituras brutas.</details>}
    </div>;
  }
  return (
    <Aviso tom={sensores.estado === "nao_configurado" ? "atencao" : "erro"}
      titulo={sensores.estado === "nao_configurado" ? "Origem dos sensores não configurada" : "Sensores indisponíveis"}>
      {sensores.estado === "indisponivel" && `${descreverCodigo(sensores.codigo) ?? ""} `}As fotografias do período continuam listadas, sem correlação.
    </Aviso>
  );
}

export function HistoricoIntegrado() {
  const [busca] = useSearchParams();
  const inicial = busca.get("inicio") && busca.get("fim") ? { inicio: busca.get("inicio")!, fim: busca.get("fim")! } : periodoRecente(24);
  const [periodo, definirPeriodo] = useState<Periodo>({ inicio: localParaRfc3339(inicial.inicio)!, fim: localParaRfc3339(inicial.fim)! });
  const [tolerancia, definirTolerancia] = useState(600);
  const [periodoInteiro, definirPeriodoInteiro] = useState(false);
  const consulta = useHistoricoIntegrado(periodo.inicio, periodo.fim, tolerancia);
  const dados = consulta.data;
  const series = useMemo(() => {
    if (!dados?.sensores.consulta) return {};
    const inicio = Date.parse(dados.inicio);
    const fim = Date.parse(dados.fim);
    return Object.fromEntries(Object.entries(seriesPorCampo(dados.sensores.consulta)).map(([campo, pontos]) => [
      campo, pontos.filter(ponto => {
        const instante = Date.parse(ponto.instante);
        return instante >= inicio && instante < fim;
      }),
    ]));
  }, [dados]);
  // Mesmo enquadramento da tela de sensores: o eixo foca nas leituras quando elas ocupam só parte do período.
  const enquadramento = useMemo(() => {
    if (!dados) return null;
    const total = { inicio: Date.parse(dados.inicio), fim: Date.parse(dados.fim) };
    return { total, foco: intervaloComDados(Object.values(series), total) };
  }, [dados, series]);
  const marcas = useMemo(() => (dados?.fotografias ?? []).flatMap((foto) => {
    const instante = instanteCaptura(foto);
    return instante ? [{ instante, rotulo: foto.foto_id.slice(0, 4) }] : [];
  }), [dados]);
  const sincronizacao = dados?.sincronizacao;
  const correspondencias = useMemo(() => new Map((dados?.correspondencias ?? []).map((item) => [item.foto_id, item])), [dados]);
  const campos = dados?.sensores.consulta ? camposParaExibicao(dados.sensores.consulta) : [];
  const unidades = dados?.sensores.consulta?.unidades ?? {};

  return (
    <>
      <Cabecalho titulo="Histórico integrado"
        descricao="Sensores e fotografias no mesmo período." />
      <Secao className="mb-4">
        <div className="flex flex-wrap items-end gap-4">
          <SeletorPeriodo inicial={inicial} aoAplicar={(novo) => { definirPeriodo(novo); definirPeriodoInteiro(false); }} />
          <Rotulo texto="Tolerância foto ↔ leitura">
            <Selecao value={tolerancia} onChange={(e) => definirTolerancia(Number(e.target.value))}>
              {TOLERANCIAS.map((valor) => <option key={valor} value={valor}>{valor < 60 ? `${valor} s` : `${valor / 60} min`}</option>)}
            </Selecao>
          </Rotulo>
        </div>
        <details className="mt-2 text-xs text-slate-500"><summary>Critério de associação</summary>Leitura mais próxima dentro da tolerância; em empate, a anterior. Sem interpolação.</details>
      </Secao>

      {consulta.isPending && <Carregando />}
      {consulta.isError && <FalhaConsulta erro={consulta.error} />}
      {dados && (
        <div className="flex flex-col gap-4">
          <EstadoSensores sensores={dados.sensores} />

          {dados.sensores.consulta && (dados.sensores.consulta.quantidade === 0 ? (
            <Secao><Vazio titulo="Sem leituras de sensores no período" /></Secao>
          ) : (
            <div className="flex flex-col gap-3">
              {(marcas.length > 0 || enquadramento?.foco) && <div className="flex flex-wrap items-center justify-between gap-2">
                {marcas.length > 0 ? <p className="flex items-center gap-2 text-xs text-slate-600">
                  <span aria-hidden className="inline-block h-3.5 border-l-2 border-dashed border-orange-700/60" />
                  Linhas tracejadas: horário de captura das fotografias
                </p> : <span />}
                {enquadramento?.foco && <AlternarEnquadramento periodoInteiro={periodoInteiro}
                  aoAlternar={() => definirPeriodoInteiro(!periodoInteiro)} />}
              </div>}
              <div className="grid gap-4 [grid-template-columns:repeat(auto-fit,minmax(min(100%,20rem),1fr))]">
                {campos.map((campo) => (
                  <CartaoSerie key={campo} campo={campo} titulo={CAMPO_SENSOR[campo] ?? campo} unidade={unidades[campo] ?? null}
                    pontos={series[campo]} intervalo={(!periodoInteiro && enquadramento?.foco) || enquadramento!.total} marcas={marcas}
                    janelaSegundos={dados.sensores.consulta?.agregacao?.janela_segundos}
                    chaveVisao={`${dados.inicio}:${dados.fim}:${periodoInteiro}`} mensagemVazia="Sem valores no período" />
                ))}
              </div>
            </div>
          ))}

          <Secao titulo={`Fotografias e leituras ambientais (${dados.fotografias.length}${dados.fotografias_truncadas ? "+" : ""})`}>
            {dados.fotografias.length === 0 ? (
              <Vazio titulo="Nenhuma fotografia capturada no período"  />
            ) : (
              <div className="overflow-x-auto">
                <table className="w-full min-w-[720px] text-sm">
                  <thead className="text-left text-xs uppercase tracking-wide text-slate-500">
                    <tr>
                      <th className="pb-2 font-medium">Fotografia</th><th className="pb-2 font-medium">Captura</th>
                      {campos.map((campo) => <th key={campo} className="pb-2 font-medium">{CAMPO_SENSOR[campo] ?? campo}</th>)}
                      {sincronizacao?.disponivel && <th className="pb-2 font-medium">Associação persistida</th>}
                    </tr>
                  </thead>
                  <tbody className="divide-y divide-slate-100">
                    {dados.fotografias.map((foto) => {
                      const correspondencia = correspondencias.get(foto.foto_id);
                      return (
                        <tr key={foto.foto_id} className="align-top">
                          <td className="py-1.5">
                            <Link to={`/fotografias/${foto.foto_id}`} className="block w-24 font-mono text-xs text-destaque underline">
                              <MiniaturaProtegida fotoId={foto.foto_id} descricao={`Fotografia ${foto.foto_id.slice(0, 8)}`}
                                armazenada={foto.estado_armazenamento === "armazenado"} />
                              </Link>
                            <div><Selo rotulo={ESTADO_ANALISE[foto.estado_analise]} /></div>
                          </td>
                          <td className="py-1.5 text-xs">
                            <span className="flex flex-col gap-1">
                              <time title={foto.fonte_horario === "navegador_declarado" ? "Horário do dispositivo na captura" : "Horário da captura"}>{formatarInstante(instanteCaptura(foto))}</time>

                            </span>
                          </td>
                          {campos.map((campo) => {
                            const leitura = correspondencia?.leituras[campo];
                            return (
                              <td key={campo} className="py-1.5 text-xs">
                                {leitura ? (
                                  <span className="flex flex-col">
                                    <span className="tabular-nums font-medium">{formatarValorAmbiental(campo, leitura.valor, unidades[campo] ?? null)}</span>
                                    <span className="text-slate-500">{formatarDiferenca(leitura.diferenca_segundos)}</span>
                                  </span>
                                ) : <span className="text-slate-500">Sem leitura</span>}
                              </td>
                            );
                          })}
                          {sincronizacao?.disponivel && (
                            <td className="py-1.5 text-xs">
                              <Selo rotulo={rotuloSincronizacao(sincronizacao.fotos[foto.foto_id]?.estado ?? "nao_enfileirada",
                                sincronizacao.fotos[foto.foto_id]?.erro_codigo, aguardandoLeituras(sincronizacao.fotos[foto.foto_id]))} />
                            </td>
                          )}
                        </tr>
                      );
                    })}
                  </tbody>
                </table>
              </div>
            )}
          </Secao>

          <Secao titulo={`Enviadas no período sem horário de captura (${dados.fotografias_sem_horario_confiavel.length}${dados.fotografias_sem_horario_truncadas ? "+" : ""})`}>
            {dados.fotografias_sem_horario_confiavel.length === 0 ? (
              <Vazio titulo="Nenhuma" />
            ) : (
              <>
                <p className="mb-2 text-xs text-slate-500">Listadas pelo horário de envio apenas para referência; não são correlacionadas com sensores.</p>
                <ul className="flex flex-wrap gap-2">
                  {dados.fotografias_sem_horario_confiavel.map((foto) => (
                    <li key={foto.foto_id}>
                      <Link to={`/fotografias/${foto.foto_id}`} className="inline-flex items-center gap-2 rounded border border-slate-200 px-2 py-1 text-xs hover:border-slate-400">
                        <span className="font-mono">{foto.foto_id.slice(0, 8)}</span>
                        <Selo rotulo={FONTE_HORARIO[foto.fonte_horario]} />
                        <Selo rotulo={ESTADO_ANALISE[foto.estado_analise]} />
                        <span className="text-slate-500">envio {formatarInstante(foto.enviada_em)}</span>
                      </Link>
                    </li>
                  ))}
                </ul>
              </>
            )}
          </Secao>
          <details className="text-xs text-slate-500"><summary>Detalhes da consulta</summary>Requisição: {dados.identificador_requisicao}</details>
        </div>
      )}
    </>
  );
}
