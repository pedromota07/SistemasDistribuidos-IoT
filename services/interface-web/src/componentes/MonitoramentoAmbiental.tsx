import { Link } from "react-router-dom";
import { useMonitoramentoAmbiental } from "../api/consultas";
import { formatarInstante } from "../util/datas";
import { CAMPO_SENSOR, ORIGEM_SENSORES } from "../util/rotulos";
import { alertaTemperatura, CAMPOS_AMBIENTAIS, ultimaLeitura, valorAmbiental, LIMITE_TEMPERATURA_C } from "../util/monitoramento";
import type { RespostaSensores } from "../api/tipos";
import { Aviso, Carregando, FalhaConsulta, Metrica, Secao, Vazio } from "./base";

const numeros = new Intl.NumberFormat("pt-BR", { maximumFractionDigits: 2 });

export function AlertaTemperatura({ dados, historico = false }: { dados: RespostaSensores; historico?: boolean }) {
  const leitura = alertaTemperatura(dados);
  if (!leitura) return null;
  return <Aviso tom="erro" titulo={historico ? "Temperatura acima do limite no período" : "Alerta de temperatura"}>
    Última leitura {historico ? "do período" : "disponível"}: {numeros.format(leitura.valor!)} °C
    (limite: {LIMITE_TEMPERATURA_C} °C), em {formatarInstante(leitura.instante)}.
    {dados.origem === "simulada" && " Dados simulados."}
  </Aviso>;
}

export function MonitoramentoAmbiental({ habilitado }: { habilitado: boolean }) {
  const consulta = useMonitoramentoAmbiental(habilitado);
  if (!habilitado) return null;
  const dados = consulta.data;
  return <Secao titulo="Monitoramento ambiental" className="mb-4" acoes={
    <Link to="/sensores" className="text-sm text-destaque underline">Ver gráficos</Link>
  }>
    <p className="mb-3 text-xs text-slate-600">Últimas leituras dos últimos 15 minutos · atualização a cada 5 s com a aba ativa.</p>
    {consulta.isPending && <Carregando texto="Consultando sensores." />}
    {consulta.isError && <FalhaConsulta erro={consulta.error} />}
    {dados && !consulta.isError && <>
      <p className="mb-2 text-xs text-slate-600">{ORIGEM_SENSORES[dados.origem ?? ""] ?? dados.origem}</p>
      <div className="grid gap-3 sm:grid-cols-3">
        {CAMPOS_AMBIENTAIS.map(campo => {
          const leitura = ultimaLeitura(dados, campo);
          const exibicao = leitura && valorAmbiental(campo, leitura.valor!, dados.unidades[campo] ?? null);
          return <Metrica key={campo} rotulo={CAMPO_SENSOR[campo]}
            valor={exibicao ? `${numeros.format(exibicao.valor)}${exibicao.unidade ? " " + exibicao.unidade : ""}` : "—"}
            detalhe={leitura ? formatarInstante(leitura.instante) : "Sem leitura no período"} />;
        })}
      </div>
      <div className="mt-3"><AlertaTemperatura dados={dados} /></div>
      {!dados.quantidade && <Vazio titulo="Sem dados ambientais recentes" />}
      {!dados.unidades_confirmadas && <p className="mt-2 text-xs text-slate-600">Unidades não confirmadas: alerta de temperatura indisponível.</p>}
    </>}
  </Secao>;
}
