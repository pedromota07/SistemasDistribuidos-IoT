import { useEstadoSistema, useResumoPainel } from "../api/consultas";
import type { Componente } from "../api/tipos";
import { Botao, Cabecalho, Carregando, FalhaConsulta, Secao, Selo } from "../componentes/base";
import { formatarInstante, formatarRelativo } from "../util/datas";
import { ESTADO_ANALISE, ESTADO_COMPONENTE, NOME_COMPONENTE, ORIGEM_SENSORES, descreverCodigo, rotuloVersao } from "../util/rotulos";

function detalhes(nome: string, componente: Componente) {
  if (nome === "worker_analise") {
    return (
      <>
        Sem sinal de vida no banco: o estado não é inferido.
        {" "}Última conclusão: {componente.ultima_conclusao_em ? `${formatarInstante(componente.ultima_conclusao_em)} (${formatarRelativo(componente.ultima_conclusao_em)})` : "nenhuma"}.
        {" "}Na fila: {componente.tarefas_na_fila ?? "—"} · com erro: {componente.tarefas_com_erro ?? "—"}
        {componente.versao_pipeline && <> · versão <span className="font-mono">{rotuloVersao(componente.versao_pipeline)}</span></>}
      </>
    );
  }
  if (nome === "origem_sensores" && componente.origem) return <>Origem: {ORIGEM_SENSORES[componente.origem] ?? componente.origem}</>;
  if (nome === "armazenamento_fotografias" && componente.estado === "desconhecido") return <>Sem fotografia armazenada para verificar a leitura.</>;
  return null;
}

export function EstadoOperacional() {
  const estado = useEstadoSistema();
  const resumo = useResumoPainel();
  const falhas = (resumo.data?.ultimas_tarefas ?? []).filter((tarefa) => tarefa.estado === "erro");

  return (
    <>
      <Cabecalho titulo="Estado operacional"
        descricao={estado.data ? <>Verificado {formatarRelativo(estado.data.verificado_em)} · resultado reaproveitado por até {estado.data.intervalo_cache_segundos} s</> : undefined}
        acoes={<Botao type="button" onClick={() => estado.refetch()} carregando={estado.isFetching}>Verificar</Botao>} />
      {estado.isPending && <Carregando />}
      {estado.isError && <FalhaConsulta erro={estado.error} />}
      {estado.data && (
        <Secao>
          <ul className="divide-y divide-slate-100">
            {Object.entries(estado.data.componentes).map(([nome, componente]) => (
              <li key={nome} className="flex flex-col gap-1 py-2.5 sm:flex-row sm:items-center sm:justify-between">
                <div>
                  <p className="text-sm font-medium text-slate-800">{NOME_COMPONENTE[nome] ?? nome}</p>
                  <p className="text-xs text-slate-500">{detalhes(nome, componente)}</p>
                </div>
                <div className="flex items-center gap-3">
                  <span className="text-xs text-slate-500">{formatarInstante(componente.verificado_em)}</span>
                  <Selo rotulo={ESTADO_COMPONENTE[componente.estado]} />
                </div>
              </li>
            ))}
          </ul>
        </Secao>
      )}
      <Secao titulo="Falhas recentes de análise" className="mt-4">
        {resumo.isPending ? <Carregando /> : falhas.length === 0 ? (
          <p className="text-sm text-slate-600">Nenhuma falha entre as 10 tarefas atualizadas mais recentemente.</p>
        ) : (
          <ul className="flex flex-col gap-1 text-sm">
            {falhas.map((tarefa) => (
              <li key={`${tarefa.foto_id}-${tarefa.versao_pipeline}`} className="flex flex-wrap items-center gap-2">
                <Selo rotulo={ESTADO_ANALISE.erro} />
                <span className="font-mono text-xs">{tarefa.foto_id.slice(0, 8)}</span>
                <span>{descreverCodigo(tarefa.erro_codigo) ?? "Sem código"}</span>
                <span className="text-xs text-slate-500">{formatarInstante(tarefa.atualizado_em)}</span>
              </li>
            ))}
          </ul>
        )}
      </Secao>
    </>
  );
}
