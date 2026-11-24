import { Download } from "lucide-react";
import { useMemo, useState } from "react";
import { ErroApi } from "../api/cliente";
import { useLeiturasSensores } from "../api/consultas";
import type { LeituraSensor, RespostaSensores } from "../api/tipos";
import { Aviso, Botao, Cabecalho, Carregando, FalhaConsulta, Secao, Selecao, Selo, Vazio } from "../componentes/base";
import { GraficoSerie, type PontoSerie } from "../componentes/GraficoSerie";
import { SeletorPeriodo, type Periodo } from "../componentes/SeletorPeriodo";
import { formatarInstante, formatarRelativo, localParaRfc3339, periodoRecente } from "../util/datas";
import { CAMPO_SENSOR, ORIGEM_SENSORES, descreverCodigo } from "../util/rotulos";

const TAMANHO_PAGINA_TABELA = 50;

export function seriesPorCampo(resposta: RespostaSensores) {
  const series: Record<string, PontoSerie[]> = Object.fromEntries(resposta.campos_consultados.map((campo) => [campo, []]));
  for (const leitura of resposta.leituras) {
    if (leitura.valor !== null && leitura.valor !== undefined && series[leitura.campo]) {
      series[leitura.campo].push({ instante: leitura.instante, valor: Number(leitura.valor) });
    }
  }
  return series;
}

function textoMarcadores(marcadores: LeituraSensor["marcadores"]) {
  return Object.entries(marcadores).map(([chave, valor]) => `${chave}=${valor ?? "∅"}`).join(", ");
}

export function gerarCsv(resposta: RespostaSensores) {
  const escapar = (valor: string) => (/[",\n;]/.test(valor) ? `"${valor.replace(/"/g, '""')}"` : valor);
  const linhas = ["instante_utc,campo,valor,unidade,marcadores"];
  for (const leitura of resposta.leituras) {
    linhas.push([leitura.instante, leitura.campo, leitura.valor === null ? "" : String(leitura.valor),
      resposta.unidades[leitura.campo] ?? "", textoMarcadores(leitura.marcadores)].map((valor) => escapar(String(valor))).join(","));
  }
  return linhas.join("\n");
}

function baixarCsv(resposta: RespostaSensores) {
  const url = URL.createObjectURL(new Blob([gerarCsv(resposta)], { type: "text/csv;charset=utf-8" }));
  const ancora = document.createElement("a");
  ancora.href = url;
  ancora.download = `leituras_${resposta.inicio}_${resposta.fim}.csv`.replace(/[:]/g, "-");
  ancora.click();
  URL.revokeObjectURL(url);
}

export function Sensores() {
  const inicial = periodoRecente(24);
  const [periodo, definirPeriodo] = useState<Periodo>({ inicio: localParaRfc3339(inicial.inicio)!, fim: localParaRfc3339(inicial.fim)! });
  const [atualizar, definirAtualizar] = useState<number | false>(false);
  const [campoTabela, definirCampoTabela] = useState("");
  const [pagina, definirPagina] = useState(0);
  const consulta = useLeiturasSensores(periodo.inicio, periodo.fim, atualizar);
  const dados = consulta.data;
  const series = useMemo(() => (dados ? seriesPorCampo(dados) : {}), [dados]);
  const leiturasTabela = useMemo(
    () => (dados?.leituras ?? []).filter((leitura) => !campoTabela || leitura.campo === campoTabela).slice().reverse(),
    [dados, campoTabela],
  );

  return (
    <>
      <Cabecalho titulo="Sensores" descricao="Medições consultadas em leitura na origem configurada, sem interpolação." />
      <Secao className="mb-4">
        <SeletorPeriodo inicial={inicial} aoAplicar={(novo) => { definirPeriodo(novo); definirPagina(0); }} />
        <div className="mt-3 flex items-center gap-2 text-sm">
          <label className="flex items-center gap-2">
            <span className="text-slate-600">Atualização</span>
            <Selecao value={String(atualizar)} onChange={(e) => definirAtualizar(e.target.value === "false" ? false : Number(e.target.value))}>
              <option value="false">Manual</option>
              <option value="60000">A cada 1 min</option>
              <option value="300000">A cada 5 min</option>
            </Selecao>
          </label>
          <Botao type="button" variante="fantasma" onClick={() => consulta.refetch()} carregando={consulta.isFetching}>Atualizar agora</Botao>
        </div>
      </Secao>

      {consulta.isPending && <Carregando texto="Consultando a origem dos sensores…" />}
      {consulta.isError && (
        <FalhaConsulta erro={consulta.error}
          descricao={(erro: ErroApi) => descreverCodigo(erro.codigo) ?? (erro.estado === 422 ? "Datas ou intervalo inválidos." : null)} />
      )}

      {dados && (
        <>
          <div className="mb-4 flex flex-wrap items-center gap-x-4 gap-y-1 text-sm text-slate-700">
            <span>Origem: <b>{ORIGEM_SENSORES[dados.origem ?? "remota"] ?? dados.origem}</b></span>
            <span>Leituras: <b className="tabular-nums">{dados.quantidade}</b> (limite {dados.limite})</span>
            <span>Período UTC: <span className="font-mono text-xs">{dados.inicio} → {dados.fim}</span></span>
            <span className="text-xs text-slate-500">Consultado {formatarRelativo(new Date(consulta.dataUpdatedAt).toISOString())}</span>
            {!dados.unidades_confirmadas && <Selo rotulo={{ texto: "Unidades não confirmadas pela origem", tom: "atencao" }} />}
            <span className="font-mono text-xs text-slate-400">req {dados.identificador_requisicao.slice(0, 8)}</span>
          </div>
          {dados.quantidade === 0 ? (
            <Secao><Vazio titulo="Sem dados no período" detalhe="A origem respondeu sem medições para o intervalo consultado." /></Secao>
          ) : (
            <div className="grid gap-4 xl:grid-cols-2">
              {dados.campos_consultados.map((campo) => (
                <Secao key={campo} titulo={`${CAMPO_SENSOR[campo] ?? campo}${dados.unidades[campo] ? ` (${dados.unidades[campo]})` : ""}`}
                  acoes={<span className="text-xs tabular-nums text-slate-500">{series[campo]?.length ?? 0} pontos</span>}>
                  {series[campo]?.length ? (
                    <GraficoSerie titulo={CAMPO_SENSOR[campo] ?? campo} unidade={dados.unidades[campo] ?? null}
                      pontos={series[campo]} inicio={dados.inicio} fim={dados.fim} />
                  ) : (
                    <Vazio titulo={dados.campos_ausentes.includes(campo) ? "Campo ausente no período" : "Sem valores numéricos"} />
                  )}
                </Secao>
              ))}
            </div>
          )}
          {dados.quantidade > 0 && (
            <Secao titulo="Leituras" className="mt-4" acoes={(
              <>
                <Selecao aria-label="Filtrar campo" value={campoTabela} onChange={(e) => { definirCampoTabela(e.target.value); definirPagina(0); }}>
                  <option value="">Todos os campos</option>
                  {dados.campos_consultados.map((campo) => <option key={campo} value={campo}>{CAMPO_SENSOR[campo] ?? campo}</option>)}
                </Selecao>
                <Botao type="button" onClick={() => baixarCsv(dados)}><Download aria-hidden className="h-4 w-4" /> CSV</Botao>
              </>
            )}>
              <div className="overflow-x-auto">
                <table className="w-full min-w-[640px] text-sm">
                  <thead className="text-left text-xs uppercase tracking-wide text-slate-500">
                    <tr><th className="pb-2 font-medium">Instante</th><th className="pb-2 font-medium">Campo</th><th className="pb-2 text-right font-medium">Valor</th><th className="pb-2 pl-4 font-medium">Marcadores</th></tr>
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
          {dados.quantidade >= dados.limite && (
            <div className="mt-4"><Aviso tom="atencao" titulo="Limite de leituras atingido">Reduza o intervalo para ver todas as medições.</Aviso></div>
          )}
        </>
      )}
    </>
  );
}
