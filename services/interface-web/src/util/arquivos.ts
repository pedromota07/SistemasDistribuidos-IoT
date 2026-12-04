// Validação local de fotografias antes do envio. A API valida de novo pelos bytes reais;
// aqui o objetivo é recusar cedo, com mensagem clara, sem alterar nem converter o arquivo.
import { formatarBytes } from "./datas";

export const LIMITE_BYTES = 8 * 1024 * 1024;
export const TIPOS_ACEITOS = ["image/jpeg", "image/png"] as const;
export const ACEITE_ENTRADA = "image/jpeg,image/png";

export type FormatoDetectado = "jpeg" | "png" | "heif" | "desconhecido";

const EXTENSOES: Record<string, "jpeg" | "png" | "heif"> = {
  ".jpg": "jpeg", ".jpeg": "jpeg", ".png": "png", ".heic": "heif", ".heif": "heif",
};
const TIPOS_HEIF = ["image/heic", "image/heif", "image/heic-sequence", "image/heif-sequence"];
const MARCAS_HEIF = ["heic", "heix", "hevc", "hevx", "heim", "heis", "mif1", "msf1"];

export const MENSAGEM_HEIF =
  "Formato HEIC/HEIF não é aceito. Envie JPEG ou PNG (no iPhone: Ajustes › Câmera › Formatos › Mais Compatível).";
export const MENSAGEM_FORMATO = "Formato não aceito. Envie JPEG ou PNG.";
export const MENSAGEM_DIVERGENTE = "O conteúdo não corresponde ao tipo ou à extensão do arquivo.";

function extensao(nome: string) {
  const posicao = nome.lastIndexOf(".");
  return posicao > 0 ? nome.slice(posicao).toLowerCase() : "";
}

/** Formato pela assinatura dos primeiros bytes (não pelo nome nem pelo tipo declarado). */
export function detectarFormato(bytes: Uint8Array): FormatoDetectado {
  if (bytes.length >= 3 && bytes[0] === 0xff && bytes[1] === 0xd8 && bytes[2] === 0xff) return "jpeg";
  const png = [0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a];
  if (bytes.length >= 8 && png.every((valor, indice) => bytes[indice] === valor)) return "png";
  if (bytes.length >= 12) {
    const caixa = String.fromCharCode(...bytes.slice(4, 8));
    const marca = String.fromCharCode(...bytes.slice(8, 12));
    if (caixa === "ftyp" && MARCAS_HEIF.includes(marca)) return "heif";
  }
  return "desconhecido";
}

export function lerInicio(arquivo: Blob, quantidade = 16): Promise<Uint8Array> {
  return new Promise((resolver, rejeitar) => {
    const leitor = new FileReader();
    leitor.onload = () => resolver(new Uint8Array(leitor.result as ArrayBuffer));
    leitor.onerror = () => rejeitar(leitor.error ?? new Error("Falha ao ler o arquivo."));
    leitor.readAsArrayBuffer(arquivo.slice(0, quantidade));
  });
}

function formatoDeclarado(arquivo: File): "jpeg" | "png" | "heif" | "outro" | null {
  const tipo = arquivo.type.toLowerCase();
  if (tipo === "image/jpeg") return "jpeg";
  if (tipo === "image/png") return "png";
  if (TIPOS_HEIF.includes(tipo)) return "heif";
  if (tipo && tipo !== "application/octet-stream") return "outro";
  // Alguns navegadores móveis entregam arquivos sem tipo: usa a extensão apenas como declaração;
  // sem tipo nem extensão conhecida, a assinatura dos bytes decide em verificarArquivo.
  return EXTENSOES[extensao(arquivo.name)] ?? null;
}

/** Validação síncrona: tipo declarado/extensão, arquivo vazio e limite de 8 MiB. */
export function validarArquivo(arquivo: File): string | null {
  const declarado = formatoDeclarado(arquivo);
  if (declarado === "heif") return MENSAGEM_HEIF;
  if (declarado === "outro") return MENSAGEM_FORMATO;
  if (arquivo.size === 0) return "Arquivo vazio.";
  if (arquivo.size > LIMITE_BYTES) return `Arquivo de ${formatarBytes(arquivo.size)} acima do limite de 8 MiB.`;
  return null;
}

/** Validação completa: inclui a assinatura dos bytes e a coerência com o tipo e a extensão. */
export async function verificarArquivo(arquivo: File): Promise<string | null> {
  const recusa = validarArquivo(arquivo);
  if (recusa) return recusa;
  let detectado: FormatoDetectado;
  try {
    detectado = detectarFormato(await lerInicio(arquivo));
  } catch {
    return "Não foi possível ler o arquivo selecionado.";
  }
  if (detectado === "heif") return MENSAGEM_HEIF;
  if (detectado === "desconhecido") return MENSAGEM_FORMATO;
  const declarado = formatoDeclarado(arquivo);
  const porExtensao = EXTENSOES[extensao(arquivo.name)];
  if ((declarado && declarado !== detectado) || (porExtensao && porExtensao !== detectado)) return MENSAGEM_DIVERGENTE;
  return null;
}
