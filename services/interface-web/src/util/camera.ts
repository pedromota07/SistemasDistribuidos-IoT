// Acesso à câmera com APIs nativas (getUserMedia + canvas). Nenhum quadro sai do aparelho
// a não ser pelo envio explícito à API; nada é guardado no navegador.
import { LIMITE_BYTES } from "./arquivos";

export type MotivoIndisponivel =
  | "sem_suporte" | "contexto_inseguro" | "permissao_negada" | "sem_camera" | "camera_ocupada" | "falha";

export type SentidoCamera = "environment" | "user";

export const MENSAGEM_CAMERA: Record<MotivoIndisponivel, { titulo: string; detalhe: string }> = {
  sem_suporte: { titulo: "Câmera indisponível neste navegador", detalhe: "O navegador não oferece acesso à câmera pela página." },
  contexto_inseguro: { titulo: "Câmera exige conexão HTTPS", detalhe: "Abra a interface pelo endereço HTTPS da rede privada." },
  permissao_negada: { titulo: "Permissão de câmera negada", detalhe: "Libere a câmera para este site nas configurações do navegador e tente novamente." },
  sem_camera: { titulo: "Nenhuma câmera encontrada", detalhe: "Conecte uma câmera ou use outro aparelho." },
  camera_ocupada: { titulo: "Câmera em uso", detalhe: "Feche outros aplicativos ou abas que estejam usando a câmera e tente novamente." },
  falha: { titulo: "Não foi possível iniciar a câmera", detalhe: "Tente novamente. Se persistir, use a seleção de arquivos." },
};

/** Motivo pelo qual a câmera não pode ser usada nesta página, ou null se a API existe. */
export function verificarSuporteCamera(): MotivoIndisponivel | null {
  if (typeof window !== "undefined" && window.isSecureContext === false) return "contexto_inseguro";
  if (typeof navigator === "undefined" || typeof navigator.mediaDevices?.getUserMedia !== "function") return "sem_suporte";
  return null;
}

export function classificarErroCamera(erro: unknown): MotivoIndisponivel {
  const nome = erro instanceof Error || (typeof erro === "object" && erro !== null && "name" in erro)
    ? String((erro as { name: unknown }).name) : "";
  switch (nome) {
    case "NotAllowedError":
    case "PermissionDeniedError":
    case "SecurityError":
      return "permissao_negada";
    case "NotFoundError":
    case "DevicesNotFoundError":
    case "OverconstrainedError":
      return "sem_camera";
    case "NotReadableError":
    case "TrackStartError":
    case "AbortError":
      return "camera_ocupada";
    default:
      return "falha";
  }
}

/**
 * Abre a câmera preferindo o sentido pedido (traseira = "environment"). `ideal` não falha quando
 * o sentido não existe (notebook); restrições recusadas mesmo assim caem para `video: true`.
 */
export async function abrirCamera(sentido: SentidoCamera = "environment"): Promise<MediaStream> {
  const midia = navigator.mediaDevices;
  try {
    return await midia.getUserMedia({
      audio: false,
      video: { facingMode: { ideal: sentido }, width: { ideal: 1920 }, height: { ideal: 1080 } },
    });
  } catch (erro) {
    const nome = (erro as { name?: string } | null)?.name;
    if (nome === "OverconstrainedError" || nome === "ConstraintNotSatisfiedError") {
      return midia.getUserMedia({ audio: false, video: true });
    }
    throw erro;
  }
}

/** Encerra todas as trilhas: o indicador de câmera do aparelho apaga imediatamente. */
export function encerrarFluxo(fluxo: MediaStream | null | undefined) {
  fluxo?.getTracks().forEach((trilha) => trilha.stop());
}

export async function contarCameras(): Promise<number> {
  try {
    const dispositivos = await navigator.mediaDevices.enumerateDevices();
    return dispositivos.filter((dispositivo) => dispositivo.kind === "videoinput").length;
  } catch {
    return 0;
  }
}

export function sentidoDoFluxo(fluxo: MediaStream | null): SentidoCamera | null {
  const trilha = fluxo?.getVideoTracks()[0];
  const sentido = trilha?.getSettings?.().facingMode;
  return sentido === "user" || sentido === "environment" ? sentido : null;
}

function paraBlob(canvas: HTMLCanvasElement, tipo: string, qualidade: number): Promise<Blob | null> {
  return new Promise((resolver) => canvas.toBlob(resolver, tipo, qualidade));
}

export interface QuadroCapturado {
  blob: Blob;
  // Relógio do aparelho no instante em que o quadro foi copiado do vídeo.
  capturadoEm: Date;
  largura: number;
  altura: number;
}

/** Copia o quadro atual do vídeo para JPEG (até 8 MiB), registrando o instante da cópia. */
export async function capturarQuadro(video: HTMLVideoElement, agora: () => Date = () => new Date()): Promise<QuadroCapturado> {
  const largura = video.videoWidth;
  const altura = video.videoHeight;
  if (!largura || !altura) throw new Error("Vídeo da câmera ainda sem imagem.");
  const canvas = document.createElement("canvas");
  canvas.width = largura;
  canvas.height = altura;
  const contexto = canvas.getContext("2d");
  if (!contexto) throw new Error("Canvas indisponível.");
  const capturadoEm = agora();
  contexto.drawImage(video, 0, 0, largura, altura);
  try {
    for (const qualidade of [0.92, 0.85, 0.75, 0.6]) {
      const blob = await paraBlob(canvas, "image/jpeg", qualidade);
      if (!blob) break;
      if (blob.size <= LIMITE_BYTES) return { blob, capturadoEm, largura, altura };
    }
  } finally {
    // Libera a memória do bitmap imediatamente (relevante em celulares).
    canvas.width = 0;
    canvas.height = 0;
  }
  throw new Error("Não foi possível codificar a fotografia.");
}
