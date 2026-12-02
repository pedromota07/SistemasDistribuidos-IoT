import * as Dialog from "@radix-ui/react-dialog";
import { useQueryClient } from "@tanstack/react-query";
import { Upload, X } from "lucide-react";
import { useRef, useState } from "react";
import { Link } from "react-router-dom";
import { ErroApi, enviarComProgresso } from "../api/cliente";
import type { Fotografia } from "../api/tipos";
import { formatarBytes } from "../util/datas";
import { descreverCodigo } from "../util/rotulos";
import { Botao, Selo } from "./base";

export const LIMITE_BYTES = 8 * 1024 * 1024;
const TIPOS_ACEITOS = ["image/jpeg", "image/png"];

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

export function validarArquivo(arquivo: File): string | null {
  if (!TIPOS_ACEITOS.includes(arquivo.type)) return "Formato não aceito. Envie JPEG ou PNG.";
  if (arquivo.size === 0) return "Arquivo vazio.";
  if (arquivo.size > LIMITE_BYTES) return `Arquivo de ${formatarBytes(arquivo.size)} acima do limite de 8 MiB.`;
  return null;
}

function novaChave() {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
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

  const adicionar = (arquivos: FileList | null) => {
    if (!arquivos) return;
    const novos = Array.from(arquivos).map((arquivo): ItemEnvio => {
      const recusa = validarArquivo(arquivo);
      return { id: novaChave(), arquivo, chaveIdempotencia: novaChave(), estado: recusa ? "recusado" : "fila", progresso: 0, mensagem: recusa ?? undefined };
    });
    definirItens((atuais) => [...atuais, ...novos]);
  };

  const enviarTodos = async () => {
    definirEnviando(true);
    // Sequencial: evita vários corpos de até 8 MiB simultâneos na API.
    for (const item of itens.filter((atual) => atual.estado === "fila" || atual.estado === "falhou")) {
      atualizar(item.id, { estado: "enviando", progresso: 0, mensagem: undefined });
      const dados = new FormData();
      dados.append("arquivo", item.arquivo, item.arquivo.name);
      try {
        const { estado, corpo } = await enviarComProgresso<Fotografia>(
          "/api/fotografias", dados, { "Idempotency-Key": item.chaveIdempotencia },
          ({ enviados, total }) => atualizar(item.id, { progresso: Math.round((enviados / total) * 100) }),
        );
        atualizar(item.id, { estado: estado === 200 ? "repetido" : "enviado", progresso: 100, foto: corpo });
      } catch (erro) {
        const mensagem = erro instanceof ErroApi ? (descreverCodigo(erro.codigo) ?? erro.message) : "Falha no envio.";
        const definitivo = erro instanceof ErroApi && [413, 415, 422, 409].includes(erro.estado);
        atualizar(item.id, { estado: definitivo ? "recusado" : "falhou", mensagem });
        if (erro instanceof ErroApi && erro.estado === 401) break;
      }
    }
    definirEnviando(false);
    clienteConsultas.invalidateQueries({ queryKey: ["fotografias"] });
    clienteConsultas.invalidateQueries({ queryKey: ["painel"] });
  };

  const pendentes = itens.some((item) => item.estado === "fila" || item.estado === "falhou");

  return (
    <Dialog.Root open={aberto} onOpenChange={(valor) => { if (!enviando) definirAberto(valor); }}>
      <Dialog.Trigger asChild>
        <Botao variante="primario"><Upload aria-hidden className="h-4 w-4" /> Enviar fotografias</Botao>
      </Dialog.Trigger>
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
          <input ref={entrada} type="file" accept="image/jpeg,image/png" multiple className="sr-only" aria-label="Selecionar arquivos"
            onChange={(e) => { adicionar(e.target.files); e.target.value = ""; }} />
          <div className="mb-3 flex gap-2">
            <Botao type="button" onClick={() => entrada.current?.click()} disabled={enviando}>Selecionar arquivos</Botao>
            <Botao type="button" variante="primario" onClick={enviarTodos} disabled={!pendentes} carregando={enviando}>Enviar</Botao>
          </div>
          {itens.length > 0 && (
            <ul className="divide-y divide-slate-100 rounded border border-slate-200">
              {itens.map((item) => (
                <li key={item.id} className="flex flex-col gap-1 px-3 py-2 text-sm">
                  <div className="flex items-center justify-between gap-2">
                    <span className="truncate" title={item.arquivo.name}>{item.arquivo.name} <span className="text-xs text-slate-500">({formatarBytes(item.arquivo.size)})</span></span>
                    <Selo rotulo={ROTULO_ITEM[item.estado]} />
                  </div>
                  {item.estado === "enviando" && (
                    <div className="h-1.5 w-full overflow-hidden rounded bg-slate-100" role="progressbar" aria-valuenow={item.progresso} aria-valuemin={0} aria-valuemax={100}>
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
  );
}
