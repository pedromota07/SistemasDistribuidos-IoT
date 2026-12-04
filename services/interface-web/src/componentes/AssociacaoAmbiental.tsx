import { useAssociacaoAmbiental } from "../api/consultas";
import type { AssociacaoAmbiental as Dados, GrandezaAssociada } from "../api/tipos";
import { formatarDiferenca, formatarInstante } from "../util/datas";
import {
  CONFIABILIDADE_HORARIO, ESTADO_GRANDEZA, MOTIVO_HORARIO, VERIFICACAO_INFLUX, descreverCodigo, rotuloSincronizacao,
} from "../util/rotulos";
import { Aviso, Carregando, FalhaConsulta, ListaDefinicao, Secao, Selo } from "./base";

const GRANDEZAS: { chave: "temperatura" | "umidade" | "pressao"; nome: string }[] = [
  { chave: "temperatura", nome: "Temperatura" },
  { chave: "umidade", nome: "Umidade" },
  { chave: "pressao", nome: "Pressão" },
];

const numero = new Intl.NumberFormat("pt-BR", { maximumFractionDigits: 3 });

// Unidade exatamente como a tag da leitura no InfluxDB; sem tag, nenhuma unidade é presumida.
function valorComUnidade(item: GrandezaAssociada) {
  if (item.valor === undefined || item.valor === null) return "—";
  return item.unidade ? `${numero.format(item.valor)} ${item.unidade}` : `${numero.format(item.valor)} (unidade não informada)`;
}

function Conteudo({ dados }: { dados: Dados }) {
  const { sincronizacao, associacao, horario, politica } = dados;
  const aguardando = sincronizacao.estado === "pendente" && !sincronizacao.erro_codigo && !sincronizacao.calculado_em;
  const rotulo = rotuloSincronizacao(sincronizacao.estado, sincronizacao.erro_codigo, aguardando);
  return (
    <div className="flex flex-col gap-3">
      <ListaDefinicao itens={[
        ["Sincronização", <span className="flex flex-wrap items-center gap-2"><Selo rotulo={rotulo} />
          {sincronizacao.erro_codigo && sincronizacao.estado !== "sincronizado" && (
            <span className="text-xs text-slate-600">{descreverCodigo(sincronizacao.erro_codigo)}</span>)}</span>],
        ...(sincronizacao.sincronizado_em ? [["Gravada em", formatarInstante(sincronizacao.sincronizado_em)] as [string, string]] : []),
        ...(sincronizacao.estado === "pendente" && sincronizacao.proxima_execucao
          ? [["Próxima tentativa", formatarInstante(sincronizacao.proxima_execucao)] as [string, string]] : []),
        ...(dados.persistencia_influx ? [["InfluxDB", <Selo rotulo={VERIFICACAO_INFLUX[dados.persistencia_influx.verificacao]} />] as [string, JSX.Element]] : []),
        ["Horário usado", horario.utilizavel
          ? <span className="flex flex-wrap items-center gap-2">{formatarInstante(horario.instante_referencia)}
              {horario.confiabilidade && <Selo rotulo={CONFIABILIDADE_HORARIO[horario.confiabilidade]} />}</span>
          : <span className="text-slate-600">{MOTIVO_HORARIO[horario.motivo ?? ""] ?? "Sem horário de captura utilizável."}</span>],
        ["Tolerância", `±${politica.tolerancia_segundos} s · leitura bruta mais próxima por grandeza`],
      ]} />
      {associacao ? (
        <div className="overflow-x-auto">
          <table className="w-full min-w-[34rem] text-left text-sm">
            <thead className="text-xs text-slate-500">
              <tr><th className="py-1.5 font-medium">Grandeza</th><th className="font-medium">Valor</th><th className="font-medium">Sensor</th>
                <th className="font-medium">Leitura</th><th className="font-medium">Diferença</th><th className="font-medium">Estado</th></tr>
            </thead>
            <tbody className="divide-y divide-slate-100">
              {GRANDEZAS.map(({ chave, nome }) => {
                const item = associacao.grandezas[chave];
                const encontrada = item.estado === "correspondencia_encontrada";
                return (
                  <tr key={chave}>
                    <td className="py-1.5 font-medium text-slate-800">{nome}</td>
                    <td className="tabular-nums">{encontrada ? valorComUnidade(item) : "—"}</td>
                    <td className="font-mono text-xs">{encontrada ? item.sensor_id ?? "—" : "—"}</td>
                    <td className="text-xs">{encontrada ? formatarInstante(item.instante_leitura) : "—"}</td>
                    <td className="text-xs">{encontrada && item.diferenca_segundos !== undefined ? formatarDiferenca(item.diferenca_segundos) : "—"}</td>
                    <td><Selo rotulo={ESTADO_GRANDEZA[item.estado]} /></td>
                  </tr>
                );
              })}
            </tbody>
          </table>
          <p className="mt-2 text-xs text-slate-500">
            Valores copiados das leituras originais do InfluxDB ({associacao.origem_leituras ?? "sem consulta"}); versão {associacao.versao_politica}.
          </p>
        </div>
      ) : (
        <Aviso tom="neutro" titulo={aguardando && sincronizacao.proxima_execucao
          ? `Associação calculada após ${formatarInstante(sincronizacao.proxima_execucao)}` : "Associação ainda não calculada"} />
      )}
    </div>
  );
}

export function AssociacaoAmbiental({ fotoId, armazenada }: { fotoId: string; armazenada: boolean }) {
  const consulta = useAssociacaoAmbiental(fotoId, armazenada);
  return (
    <Secao titulo="Associação ambiental">
      {!armazenada ? <p className="text-sm text-slate-600">Disponível após o armazenamento da fotografia.</p>
        : consulta.isPending ? <Carregando />
        : consulta.isError ? <FalhaConsulta erro={consulta.error} />
        : <Conteudo dados={consulta.data} />}
    </Secao>
  );
}
