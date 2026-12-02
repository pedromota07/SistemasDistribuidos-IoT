import { useState } from "react";
import { Botao, Entrada, Rotulo } from "./base";
import { FUSO_LOCAL, localParaRfc3339, periodoRecente } from "../util/datas";

export interface Periodo {
  inicio: string;
  fim: string;
}

const ATALHOS = [{ texto: "15 min", horas: 0.25 }, { texto: "1 h", horas: 1 }, { texto: "6 h", horas: 6 },
  { texto: "24 h", horas: 24 }, { texto: "7 dias", horas: 168 }];

/** Período em horário local; a consulta usa RFC 3339 com o deslocamento explícito do navegador. */
export function SeletorPeriodo({ inicial, janelaMaximaDias = 7, aoAplicar }: {
  inicial: { inicio: string; fim: string };
  janelaMaximaDias?: number;
  aoAplicar: (periodo: Periodo, horasRecentes: number | null) => void;
}) {
  const [campos, definirCampos] = useState(inicial);
  const [erro, definirErro] = useState<string | null>(null);

  const aplicar = (valores = campos, horasRecentes: number | null = null) => {
    const inicio = localParaRfc3339(valores.inicio);
    const fim = localParaRfc3339(valores.fim);
    if (!inicio || !fim) return definirErro("Informe início e fim.");
    const duracao = new Date(fim).getTime() - new Date(inicio).getTime();
    if (duracao <= 0) return definirErro("O início deve ser anterior ao fim.");
    if (duracao > janelaMaximaDias * 86400_000) return definirErro(`Intervalo máximo de ${janelaMaximaDias} dias.`);
    definirErro(null);
    aoAplicar({ inicio, fim }, horasRecentes);
    return undefined;
  };

  return (
    <form className="flex flex-wrap items-end gap-3" onSubmit={(evento) => { evento.preventDefault(); aplicar(); }}>
      <Rotulo texto="Início">
        <Entrada type="datetime-local" value={campos.inicio} onChange={(e) => definirCampos({ ...campos, inicio: e.target.value })} />
      </Rotulo>
      <Rotulo texto="Fim">
        <Entrada type="datetime-local" value={campos.fim} onChange={(e) => definirCampos({ ...campos, fim: e.target.value })} />
      </Rotulo>
      <Botao type="submit" variante="primario">Consultar</Botao>
      <div className="flex items-center gap-1" role="group" aria-label="Períodos recentes">
        {ATALHOS.filter((atalho) => atalho.horas <= janelaMaximaDias * 24).map((atalho) => (
          <Botao key={atalho.texto} type="button" variante="fantasma" className="px-2"
            onClick={() => { const valores = periodoRecente(atalho.horas); definirCampos(valores); aplicar(valores, atalho.horas); }}>
            {atalho.texto}
          </Botao>
        ))}
      </div>
      <span className="w-full text-xs text-slate-500">Fuso: {FUSO_LOCAL}. Janela máxima de {janelaMaximaDias} dias.</span>
      {erro && <span role="alert" className="w-full text-xs text-red-700">{erro}</span>}
    </form>
  );
}
