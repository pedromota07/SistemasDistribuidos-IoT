// Envio único para POST /api/fotografias (multipart, campo "arquivo"), usado pela seleção de
// arquivos e pela câmera. Os bytes do Blob/File são enviados como estão, sem Base64 nem conversão.
import { ErroApi, enviarComProgresso, type ProgressoEnvio } from "./cliente";
import type { Fotografia } from "./tipos";
import { descreverCodigo } from "../util/rotulos";

export const CABECALHO_HORARIO_DECLARADO = "X-Horario-Captura-Declarado";

export interface PedidoEnvio {
  arquivo: Blob;
  nomeArquivo: string;
  // Gerada uma vez por fotografia e reaproveitada em toda nova tentativa do mesmo arquivo.
  chaveIdempotencia: string;
  // Só para quadro capturado pela câmera no navegador: RFC 3339 com fuso, do instante do quadro.
  horarioDeclarado?: string;
}

export interface ResultadoEnvio {
  foto: Fotografia;
  repetido: boolean;
}

export interface FalhaEnvio {
  mensagem: string;
  // Definitiva: repetir o mesmo pedido não muda o resultado (formato, tamanho, conflito, permissão).
  definitiva: boolean;
  sessaoEncerrada: boolean;
}

export function novaChaveIdempotencia() {
  const bytes = crypto.getRandomValues(new Uint8Array(16));
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
}

export async function enviarFotografia(
  pedido: PedidoEnvio, aoProgredir: (progresso: ProgressoEnvio) => void, sinal?: AbortSignal,
): Promise<ResultadoEnvio> {
  const dados = new FormData();
  dados.append("arquivo", pedido.arquivo, pedido.nomeArquivo);
  const cabecalhos: Record<string, string> = { "Idempotency-Key": pedido.chaveIdempotencia };
  if (pedido.horarioDeclarado) cabecalhos[CABECALHO_HORARIO_DECLARADO] = pedido.horarioDeclarado;
  const { estado, corpo } = await enviarComProgresso<Fotografia>("/api/fotografias", dados, cabecalhos, aoProgredir, sinal);
  return { foto: corpo, repetido: estado === 200 };
}

export function classificarFalha(erro: unknown): FalhaEnvio {
  if (!(erro instanceof ErroApi)) return { mensagem: "Falha no envio.", definitiva: false, sessaoEncerrada: false };
  return {
    mensagem: descreverCodigo(erro.codigo) ?? erro.message,
    definitiva: [403, 409, 413, 415, 422].includes(erro.estado),
    sessaoEncerrada: erro.estado === 401,
  };
}
