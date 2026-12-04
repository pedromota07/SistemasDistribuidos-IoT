import { Link } from "react-router-dom";
import { MonitoramentoAmbiental } from "../componentes/MonitoramentoAmbiental";
import { useResumoPainel } from "../api/consultas";
import { Cabecalho, Carregando, FalhaConsulta, Metrica, Secao, Selo, Vazio } from "../componentes/base";
import { formatarInstante, formatarRelativo } from "../util/datas";
import { ESTADO_ANALISE, ESTADO_ARMAZENAMENTO, FONTE_HORARIO, ORIGEM_SENSORES, descreverCodigo, rotuloVersao } from "../util/rotulos";

export function VisaoGeral() {
  const resumo = useResumoPainel();

  if (resumo.isPending) return <Carregando />;
  if (resumo.isError) return <FalhaConsulta erro={resumo.error} />;
  const dados = resumo.data;
  const fotos = dados.fotografias;
  const analise = fotos.por_estado_analise;

  return (
    <>
      <Cabecalho titulo="Visão geral"
        descricao={<>Atualizado {formatarRelativo(dados.gerado_em)} · versão do pipeline <span className="font-mono">{rotuloVersao(dados.versao_pipeline)}</span></>} />
      <MonitoramentoAmbiental habilitado={dados.sensores.origem_configurada} />
      <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
        <Metrica rotulo="Fotografias" valor={fotos.total}
          detalhe={fotos.ultima_enviada_em ? `Último envio ${formatarRelativo(fotos.ultima_enviada_em)}` : "Nenhum envio registrado"} />
        <Metrica rotulo="Análises concluídas" valor={analise.concluido ?? 0} detalhe={`Na versão ${rotuloVersao(dados.versao_pipeline)}`} />
        <Metrica rotulo="Aguardando ou em processamento" valor={(analise.pendente ?? 0) + (analise.processando ?? 0)}
          detalhe={`${analise.processando ?? 0} em processamento`} />
        <Metrica rotulo="Análises com erro" valor={analise.erro ?? 0} />
      </div>

      <div className="mt-4 grid gap-4 lg:grid-cols-3">
        <Secao titulo="Fotografias por estado">
          <table className="w-full text-sm">
            <tbody className="divide-y divide-slate-100">
              {Object.entries(fotos.por_estado_armazenamento).map(([estado, quantidade]) => (
                <tr key={`a-${estado}`}><td className="py-1.5"><Selo rotulo={ESTADO_ARMAZENAMENTO[estado]} /></td><td className="py-1.5 text-right tabular-nums">{quantidade}</td></tr>
              ))}
              {Object.entries(analise).map(([estado, quantidade]) => (
                <tr key={`b-${estado}`}><td className="py-1.5"><Selo rotulo={ESTADO_ANALISE[estado]} /></td><td className="py-1.5 text-right tabular-nums">{quantidade}</td></tr>
              ))}
            </tbody>
          </table>
        </Secao>
        <Secao titulo="Horário de captura">
          <table className="w-full text-sm">
            <tbody className="divide-y divide-slate-100">
              {Object.entries(fotos.por_fonte_horario).map(([fonte, quantidade]) => (
                <tr key={fonte}><td className="py-1.5"><Selo rotulo={FONTE_HORARIO[fonte]} /></td><td className="py-1.5 text-right tabular-nums">{quantidade}</td></tr>
              ))}
            </tbody>
          </table>
          <p className="mt-2 text-xs text-slate-500">Horários EXIF com fuso e horários declarados pelo navegador, quando permitidos pela política, podem entrar na correlação.</p>
        </Secao>
        <Secao titulo="Sensores">
          {dados.sensores.origem_configurada ? (
            <p className="text-sm">Origem: <span className="font-medium">{ORIGEM_SENSORES[dados.sensores.origem ?? ""] ?? dados.sensores.origem}</span></p>
          ) : (
            <Selo rotulo={{ texto: "Origem não configurada", tom: "atencao" }} />
          )}
          <p className="mt-2 text-xs text-slate-500">
            <Link to="/sensores" className="text-destaque underline">Abrir consulta de sensores</Link>
          </p>
        </Secao>
      </div>

      <Secao titulo="Tarefas de análise recentes" className="mt-4">
        {dados.ultimas_tarefas.length === 0 ? (
          <Vazio titulo="Nenhuma tarefa registrada" />
        ) : (
          <div className="overflow-x-auto">
            <table className="w-full min-w-[640px] text-sm">
              <thead className="text-left text-xs uppercase tracking-wide text-slate-500">
                <tr><th className="pb-2 font-medium">Fotografia</th><th className="pb-2 font-medium">Versão</th><th className="pb-2 font-medium">Estado</th><th className="pb-2 font-medium">Tentativas</th><th className="pb-2 font-medium">Última atualização</th></tr>
              </thead>
              <tbody className="divide-y divide-slate-100">
                {dados.ultimas_tarefas.map((tarefa) => (
                  <tr key={`${tarefa.foto_id}-${tarefa.versao_pipeline}`}>
                    <td className="py-1.5"><Link className="font-mono text-xs text-destaque underline" to={`/fotografias/${tarefa.foto_id}?versao=${encodeURIComponent(tarefa.versao_pipeline)}`}>{tarefa.foto_id.slice(0, 8)}</Link></td>
                    <td className="py-1.5 font-mono text-xs">{rotuloVersao(tarefa.versao_pipeline)}</td>
                    <td className="py-1.5"><Selo rotulo={ESTADO_ANALISE[tarefa.estado]} titulo={descreverCodigo(tarefa.erro_codigo) ?? undefined} /></td>
                    <td className="py-1.5 tabular-nums">{tarefa.tentativas}</td>
                    <td className="py-1.5 text-xs text-slate-600">{formatarInstante(tarefa.atualizado_em)}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        )}
      </Secao>
    </>
  );
}
