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
      {!horario.utilizavel ? (
        <p className="text-sm text-slate-600">{MOTIVO_HORARIO[horario.motivo ?? ""] ?? "Sem horário de captura utilizável."} Não é possível associar as leituras ambientais.</p>
      ) : associacao ? (
        <div className="grid gap-2">
          {GRANDEZAS.map(({ chave, nome }) => {
            const item = associacao.grandezas[chave];
            const encontrada = item.estado === "correspondencia_encontrada";
            return <div key={chave} className="rounded-lg border border-slate-200 px-3 py-2">
              <div className="flex flex-wrap items-baseline justify-between gap-1">
                <span className="text-sm font-medium">{nome}</span>
                <span className="font-semibold tabular-nums">{encontrada ? valorComUnidade(item) : "Sem leitura"}</span>
              </div>
              {encontrada && <p className="mt-1 text-xs text-slate-500">{formatarInstante(item.instante_leitura)}
                {item.diferenca_segundos !== undefined && " · " + formatarDiferenca(item.diferenca_segundos)}</p>}
            </div>;
          })}
        </div>
      ) : <Aviso tom="neutro" titulo={aguardando ? "Aguardando leituras" : "Associação ainda não calculada"} />}
      {sincronizacao.erro_codigo && sincronizacao.estado !== "sincronizado" && <Aviso tom="atencao" titulo={rotulo.texto} />}
      <details className="text-xs text-slate-600">
        <summary className="cursor-pointer">Detalhes técnicos</summary>
        <div className="mt-2">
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
          {associacao && <ul className="mt-2 space-y-1">
            {GRANDEZAS.map(({ chave, nome }) => {
              const item = associacao.grandezas[chave];
              return <li key={chave}>{nome}: {ESTADO_GRANDEZA[item.estado]?.texto}{item.sensor_id ? " · " + item.sensor_id : ""}</li>;
            })}
          </ul>}
        </div>
      </details>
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
