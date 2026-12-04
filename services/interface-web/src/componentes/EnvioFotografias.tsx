import * as Dialog from "@radix-ui/react-dialog";
import { useQueryClient } from "@tanstack/react-query";
import { ImagePlus, X } from "lucide-react";
import { useRef, useState } from "react";
import { Link } from "react-router-dom";
import { classificarFalha, enviarFotografia, novaChaveIdempotencia } from "../api/envioFotografias";
import type { Fotografia } from "../api/tipos";
import { ACEITE_ENTRADA, LIMITE_BYTES, validarArquivo, verificarArquivo } from "../util/arquivos";
import { formatarBytes } from "../util/datas";
import { Botao, Selo } from "./base";

// Reexportados para compatibilidade com importações existentes.
export { LIMITE_BYTES, validarArquivo };

type EstadoItem = "fila" | "enviando" | "enviado" | "repetido" | "falhou" | "recusado";

interface ItemEnvio {
  id: string;
  arquivo: File;
  // Gerada uma vez por arquivo e reaproveitada em nova tentativa: a API devolve o mesmo registro.
  chaveIdempotencia: string;
  estado: EstadoItem;
  progresso: number;
  mensagem?: string;
  foto?: Fotografia;
}

const ROTULO_ITEM: Record<EstadoItem, { texto: string; tom: "neutro" | "info" | "sucesso" | "erro" | "atencao" }> = {
  fila: { texto: "Na fila", tom: "neutro" },
  enviando: { texto: "Enviando", tom: "info" },
  enviado: { texto: "Enviada", tom: "sucesso" },
  repetido: { texto: "Já registrada", tom: "sucesso" },
  falhou: { texto: "Falhou", tom: "erro" },
  recusado: { texto: "Recusada", tom: "atencao" },
};

export function EnvioFotografias() {
  const clienteConsultas = useQueryClient();
  const [aberto, definirAberto] = useState(false);
  const [itens, definirItens] = useState<ItemEnvio[]>([]);
  const [enviando, definirEnviando] = useState(false);
  const entrada = useRef<HTMLInputElement | null>(null);

  const atualizar = (id: string, parcial: Partial<ItemEnvio>) =>
    definirItens((atuais) => atuais.map((item) => (item.id === id ? { ...item, ...parcial } : item)));

  const adicionar = async (arquivos: FileList | null) => {
    if (!arquivos || arquivos.length === 0) return;
    // Os File selecionados são mantidos como estão: nenhum redimensionamento, conversão ou recompressão.
    const novos = await Promise.all(Array.from(arquivos).map(async (arquivo): Promise<ItemEnvio> => {
      const recusa = await verificarArquivo(arquivo);
      return { id: novaChaveIdempotencia(), arquivo, chaveIdempotencia: novaChaveIdempotencia(),
               estado: recusa ? "recusado" : "fila", progresso: 0, mensagem: recusa ?? undefined };
    }));
    definirItens((atuais) => [...atuais, ...novos]);
    definirAberto(true);
  };

  const enviarTodos = async () => {
    definirEnviando(true);
    // Sequencial: evita vários corpos de até 8 MiB simultâneos na API.
    for (const item of itens.filter((atual) => atual.estado === "fila" || atual.estado === "falhou")) {
      atualizar(item.id, { estado: "enviando", progresso: 0, mensagem: undefined });
      try {
        const { foto, repetido } = await enviarFotografia(
          { arquivo: item.arquivo, nomeArquivo: item.arquivo.name, chaveIdempotencia: item.chaveIdempotencia },
          ({ enviados, total }) => atualizar(item.id, { progresso: total ? Math.round((enviados / total) * 100) : 0 }),
        );
        atualizar(item.id, { estado: repetido ? "repetido" : "enviado", progresso: 100, foto });
      } catch (erro) {
        const falha = classificarFalha(erro);
        atualizar(item.id, { estado: falha.definitiva ? "recusado" : "falhou", mensagem: falha.mensagem });
        if (falha.sessaoEncerrada) break;
      }
    }
    definirEnviando(false);
    void clienteConsultas.invalidateQueries({ queryKey: ["fotografias"] });
    void clienteConsultas.invalidateQueries({ queryKey: ["painel"] });
  };

  const pendentes = itens.some((item) => item.estado === "fila" || item.estado === "falhou");
  const comFalha = itens.some((item) => item.estado === "falhou");
  const selecionar = () => entrada.current?.click();

  return (
    <>
      <Botao type="button" onClick={selecionar}><ImagePlus aria-hidden className="h-4 w-4" /> Selecionar arquivos</Botao>
      <input ref={entrada} type="file" accept={ACEITE_ENTRADA} multiple className="sr-only" tabIndex={-1} aria-label="Arquivos de fotografia"
        onChange={(e) => { void adicionar(e.target.files); e.target.value = ""; }} />
      <Dialog.Root open={aberto} onOpenChange={(valor) => { if (!enviando) definirAberto(valor); }}>
        <Dialog.Portal>
          <Dialog.Overlay className="fixed inset-0 z-40 bg-slate-900/40" />
          <Dialog.Content className="fixed left-1/2 top-1/2 z-50 max-h-[85vh] w-[min(42rem,calc(100vw-2rem))] -translate-x-1/2 -translate-y-1/2 overflow-y-auto rounded-md border border-slate-200 bg-white p-5 shadow-lg">
            <div className="mb-3 flex items-center justify-between">
              <Dialog.Title className="text-base font-semibold">Enviar fotografias</Dialog.Title>
              <Dialog.Close asChild><button className="rounded p-1 hover:bg-slate-100" aria-label="Fechar" disabled={enviando}><X className="h-4 w-4" /></button></Dialog.Close>
            </div>
            <Dialog.Description className="mb-3 text-sm text-slate-600">
              JPEG ou PNG originais, até 8 MiB cada. O horário de captura é lido do EXIF pela API; o envio não o substitui.
            </Dialog.Description>
            <div className="mb-3 flex flex-wrap gap-2">
              <Botao type="button" onClick={selecionar} disabled={enviando}>Adicionar arquivos</Botao>
              <Botao type="button" variante="primario" onClick={enviarTodos} disabled={!pendentes} carregando={enviando}>Enviar</Botao>
            </div>
            {comFalha && !enviando && (
              <p className="mb-2 text-xs text-slate-600">Itens com falha são reenviados com a mesma chave: a API não duplica fotografias já registradas.</p>
            )}
            {itens.length > 0 && (
              <ul className="divide-y divide-slate-100 rounded border border-slate-200">
                {itens.map((item) => (
                  <li key={item.id} className="flex flex-col gap-1 px-3 py-2 text-sm">
                    <div className="flex items-center justify-between gap-2">
                      <span className="truncate" title={item.arquivo.name}>{item.arquivo.name} <span className="text-xs text-slate-500">({formatarBytes(item.arquivo.size)})</span></span>
                      <Selo rotulo={ROTULO_ITEM[item.estado]} />
                    </div>
                    {item.estado === "enviando" && (
                      <div className="h-1.5 w-full overflow-hidden rounded bg-slate-100" role="progressbar" aria-label={`Progresso de ${item.arquivo.name}`}
                        aria-valuenow={item.progresso} aria-valuemin={0} aria-valuemax={100}>
                        <div className="h-full bg-destaque transition-all" style={{ width: `${item.progresso}%` }} />
                      </div>
                    )}
                    {item.mensagem && <span className="text-xs text-red-700">{item.mensagem}</span>}
                    {item.foto && (
                      <Link to={`/fotografias/${item.foto.foto_id}`} className="text-xs text-destaque underline" onClick={() => definirAberto(false)}>
                        Acompanhar análise
                      </Link>
                    )}
                  </li>
                ))}
              </ul>
            )}
          </Dialog.Content>
        </Dialog.Portal>
      </Dialog.Root>
    </>
  );
}
