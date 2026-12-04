import * as Dialog from "@radix-ui/react-dialog";
import { useQueryClient } from "@tanstack/react-query";
import { clsx } from "clsx";
import { Camera, CameraOff, Loader2, SwitchCamera, X } from "lucide-react";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import { Link } from "react-router-dom";
import { classificarFalha, enviarFotografia, novaChaveIdempotencia } from "../api/envioFotografias";
import type { Fotografia } from "../api/tipos";
import { ACEITE_ENTRADA, verificarArquivo } from "../util/arquivos";
import {
  MENSAGEM_CAMERA, abrirCamera, capturarQuadro, classificarErroCamera, contarCameras, encerrarFluxo, sentidoDoFluxo,
  verificarSuporteCamera, type MotivoIndisponivel, type SentidoCamera,
} from "../util/camera";
import { formatarBytes, formatarInstanteNoDeslocamento, instanteLocalRfc3339 } from "../util/datas";
import { Aviso, Botao } from "./base";
import { useUrlObjeto } from "./ImagemProtegida";

interface Captura {
  blob: Blob;
  nomeArquivo: string;
  // Fixadas no momento da captura e reaproveitadas em toda nova tentativa de envio.
  chaveIdempotencia: string;
  horarioDeclarado?: string;
  origem: "camera" | "aparelho";
  largura?: number;
  altura?: number;
}

type Etapa =
  | { tipo: "inicial"; aviso?: string }
  | { tipo: "solicitando" }
  | { tipo: "ativa" }
  | { tipo: "indisponivel"; motivo: MotivoIndisponivel }
  | { tipo: "capturada" }
  | { tipo: "enviando"; progresso: number }
  | { tipo: "falhou"; mensagem: string; definitiva: boolean }
  | { tipo: "enviada"; foto: Fotografia; repetido: boolean };

const BOTAO_ACAO = "flex-1 py-2.5 sm:flex-none sm:py-1.5";

function nomeCaptura(data: Date, tipo: string) {
  const dois = (valor: number) => String(valor).padStart(2, "0");
  const carimbo = `${data.getFullYear()}${dois(data.getMonth() + 1)}${dois(data.getDate())}-${dois(data.getHours())}${dois(data.getMinutes())}${dois(data.getSeconds())}`;
  return `captura-${carimbo}.${tipo === "image/png" ? "png" : "jpg"}`;
}

function textoStatus(etapa: Etapa) {
  switch (etapa.tipo) {
    case "inicial": return etapa.aviso ?? "Câmera desligada.";
    case "solicitando": return "Aguardando permissão para usar a câmera…";
    case "ativa": return "Câmera ativa.";
    case "indisponivel": return MENSAGEM_CAMERA[etapa.motivo].titulo;
    case "capturada": return "Fotografia capturada. Confira antes de enviar.";
    case "enviando": return `Enviando fotografia: ${etapa.progresso}%`;
    case "falhou": return `Envio não concluído: ${etapa.mensagem}`;
    case "enviada": return etapa.repetido ? "Fotografia já registrada." : "Fotografia enviada.";
  }
}

export function CapturaCamera() {
  const clienteConsultas = useQueryClient();
  const [aberto, definirAberto] = useState(false);
  const [etapa, definirEtapa] = useState<Etapa>({ tipo: "inicial" });
  const [captura, definirCaptura] = useState<Captura | null>(null);
  const [videoPronto, definirVideoPronto] = useState(false);
  const [espelhar, definirEspelhar] = useState(false);
  const [variasCameras, definirVariasCameras] = useState(false);
  const [sentido, definirSentido] = useState<SentidoCamera>("environment");
  const fluxo = useRef<MediaStream | null>(null);
  const video = useRef<HTMLVideoElement | null>(null);
  // Cada pedido de câmera recebe um número; cancelar/fechar invalida pedidos ainda pendentes.
  const pedidoCamera = useRef(0);
  const envioAtual = useRef<AbortController | null>(null);
  const entradaAparelho = useRef<HTMLInputElement | null>(null);
  const urlPrevia = useUrlObjeto(captura?.blob);
  const toque = useMemo(() => typeof window !== "undefined" && window.matchMedia?.("(pointer: coarse)").matches === true, []);

  const pararCamera = useCallback(() => {
    pedidoCamera.current += 1;
    encerrarFluxo(fluxo.current);
    fluxo.current = null;
    if (video.current) video.current.srcObject = null;
    definirVideoPronto(false);
  }, []);

  const iniciarCamera = useCallback(async (sentidoPedido: SentidoCamera) => {
    pararCamera();
    const indisponivel = verificarSuporteCamera();
    if (indisponivel) {
      definirEtapa({ tipo: "indisponivel", motivo: indisponivel });
      return;
    }
    const pedido = pedidoCamera.current;
    definirEtapa({ tipo: "solicitando" });
    try {
      const novo = await abrirCamera(sentidoPedido);
      if (pedido !== pedidoCamera.current) {
        encerrarFluxo(novo);        // cancelado enquanto a permissão era pedida
        return;
      }
      fluxo.current = novo;
      definirSentido(sentidoPedido);
      definirEspelhar(sentidoDoFluxo(novo) === "user");
      definirEtapa({ tipo: "ativa" });
      void contarCameras().then((quantidade) => {
        if (pedido === pedidoCamera.current) definirVariasCameras(quantidade > 1);
      });
    } catch (erro) {
      if (pedido === pedidoCamera.current) definirEtapa({ tipo: "indisponivel", motivo: classificarErroCamera(erro) });
    }
  }, [pararCamera]);

  // Liga o fluxo ao <video> quando ele está montado.
  useEffect(() => {
    const elemento = video.current;
    if (etapa.tipo !== "ativa" || !elemento || !fluxo.current) return;
    elemento.srcObject = fluxo.current;
    void elemento.play?.()?.catch?.(() => undefined);
  }, [etapa.tipo]);

  // A câmera não fica ligada com a página oculta (troca de aba ou de aplicativo no celular).
  useEffect(() => {
    if (etapa.tipo !== "ativa" && etapa.tipo !== "solicitando") return undefined;
    const aoMudarVisibilidade = () => {
      if (document.visibilityState === "hidden") {
        pararCamera();
        definirEtapa({ tipo: "inicial", aviso: "Câmera desligada ao sair da página." });
      }
    };
    document.addEventListener("visibilitychange", aoMudarVisibilidade);
    return () => document.removeEventListener("visibilitychange", aoMudarVisibilidade);
  }, [etapa.tipo, pararCamera]);

  // Desmontagem (troca de página, fim da sessão): encerra trilhas e envio em andamento.
  useEffect(() => () => {
    pararCamera();
    envioAtual.current?.abort();
  }, [pararCamera]);

  const abrir = () => {
    definirCaptura(null);
    definirAberto(true);
    void iniciarCamera("environment");
  };

  const fechar = () => {
    envioAtual.current?.abort();
    pararCamera();
    definirCaptura(null);
    definirEtapa({ tipo: "inicial" });
    definirAberto(false);
  };

  const fotografar = async () => {
    if (!video.current) return;
    try {
      const quadro = await capturarQuadro(video.current);
      pararCamera();
      definirCaptura({
        blob: quadro.blob, nomeArquivo: nomeCaptura(quadro.capturadoEm, quadro.blob.type),
        chaveIdempotencia: novaChaveIdempotencia(), horarioDeclarado: instanteLocalRfc3339(quadro.capturadoEm),
        origem: "camera", largura: quadro.largura, altura: quadro.altura,
      });
      definirEtapa({ tipo: "capturada" });
    } catch {
      pararCamera();
      definirEtapa({ tipo: "indisponivel", motivo: "falha" });
    }
  };

  const refazer = () => {
    if (captura?.origem === "aparelho") {
      entradaAparelho.current?.click();
      return;
    }
    definirCaptura(null);
    void iniciarCamera(sentido);
  };

  // Alternativa nativa: o aplicativo de câmera do aparelho entrega um arquivo (bytes preservados,
  // horário de captura lido do EXIF pela API; nenhum horário é declarado pelo navegador).
  const usarArquivoAparelho = async (arquivos: FileList | null) => {
    const arquivo = arquivos?.[0];
    if (!arquivo) return;
    pararCamera();
    const recusa = await verificarArquivo(arquivo);
    if (recusa) {
      definirCaptura(null);
      definirEtapa({ tipo: "falhou", mensagem: recusa, definitiva: true });
      return;
    }
    definirCaptura({ blob: arquivo, nomeArquivo: arquivo.name || "fotografia.jpg", chaveIdempotencia: novaChaveIdempotencia(), origem: "aparelho" });
    definirEtapa({ tipo: "capturada" });
  };

  const enviar = async () => {
    if (!captura) return;
    const controlador = new AbortController();
    envioAtual.current = controlador;
    definirEtapa({ tipo: "enviando", progresso: 0 });
    try {
      const resultado = await enviarFotografia(
        { arquivo: captura.blob, nomeArquivo: captura.nomeArquivo, chaveIdempotencia: captura.chaveIdempotencia,
          horarioDeclarado: captura.horarioDeclarado },
        ({ enviados, total }) => definirEtapa({ tipo: "enviando", progresso: total ? Math.round((enviados / total) * 100) : 0 }),
        controlador.signal,
      );
      definirEtapa({ tipo: "enviada", foto: resultado.foto, repetido: resultado.repetido });
      void clienteConsultas.invalidateQueries({ queryKey: ["fotografias"] });
      void clienteConsultas.invalidateQueries({ queryKey: ["painel"] });
    } catch (erro) {
      const falha = classificarFalha(erro);
      definirEtapa({ tipo: "falhou", mensagem: falha.mensagem, definitiva: falha.definitiva });
    } finally {
      if (envioAtual.current === controlador) envioAtual.current = null;
    }
  };

  const mostrarVideo = etapa.tipo === "ativa" || etapa.tipo === "solicitando";
  const mostrarPrevia = Boolean(captura && urlPrevia) && ["capturada", "enviando", "falhou", "enviada"].includes(etapa.tipo);
  const rotuloAparelho = toque ? "Abrir câmera do aparelho" : "Escolher arquivo";

  return (
    <Dialog.Root open={aberto} onOpenChange={(valor) => { if (!valor && etapa.tipo !== "enviando") fechar(); }}>
      <Botao type="button" variante="primario" onClick={abrir}><Camera aria-hidden className="h-4 w-4" /> Capturar foto</Botao>
      <Dialog.Portal>
        <Dialog.Overlay className="fixed inset-0 z-40 bg-slate-900/60" />
        <Dialog.Content
          aria-describedby="estado-captura"
          className="fixed inset-0 z-50 flex flex-col bg-white sm:inset-auto sm:left-1/2 sm:top-1/2 sm:max-h-[92vh] sm:w-[min(48rem,calc(100vw-2rem))] sm:-translate-x-1/2 sm:-translate-y-1/2 sm:rounded-md sm:border sm:border-slate-200 sm:shadow-lg">
          <div className="flex items-center justify-between border-b border-slate-200 px-4 py-2.5">
            <Dialog.Title className="text-base font-semibold">Capturar foto</Dialog.Title>
            <Dialog.Close asChild>
              <button type="button" className="rounded p-1.5 hover:bg-slate-100 disabled:opacity-50" aria-label="Fechar" disabled={etapa.tipo === "enviando"}>
                <X className="h-5 w-5" />
              </button>
            </Dialog.Close>
          </div>

          <div className="relative flex min-h-0 flex-1 items-center justify-center overflow-hidden bg-slate-950 sm:aspect-video sm:flex-none">
            {mostrarVideo && (
              <video ref={video} playsInline muted autoPlay aria-label="Imagem da câmera"
                onLoadedMetadata={() => definirVideoPronto(true)}
                className={clsx("h-full w-full object-contain", espelhar && "-scale-x-100", etapa.tipo !== "ativa" && "invisible")} />
            )}
            {mostrarPrevia && urlPrevia && (
              <img src={urlPrevia} alt="Pré-visualização da fotografia" className="h-full w-full object-contain" />
            )}
            {etapa.tipo === "solicitando" && (
              <div className="absolute inset-0 flex flex-col items-center justify-center gap-2 p-6 text-center text-sm text-slate-100">
                <Loader2 aria-hidden className="h-6 w-6 animate-spin" />
                Aguardando permissão para usar a câmera…
              </div>
            )}
            {(etapa.tipo === "inicial" || etapa.tipo === "indisponivel" || (etapa.tipo === "falhou" && !captura)) && (
              <div className="flex max-w-sm flex-col items-center gap-2 p-6 text-center text-slate-100">
                <CameraOff aria-hidden className="h-7 w-7 text-slate-400" />
                <p className="text-sm font-medium">
                  {etapa.tipo === "indisponivel" ? MENSAGEM_CAMERA[etapa.motivo].titulo
                    : etapa.tipo === "falhou" ? "Arquivo recusado" : etapa.aviso ?? "Câmera desligada"}
                </p>
                <p className="text-xs text-slate-300">
                  {etapa.tipo === "indisponivel" ? MENSAGEM_CAMERA[etapa.motivo].detalhe
                    : etapa.tipo === "falhou" ? etapa.mensagem : "Ative a câmera para fotografar."}
                </p>
              </div>
            )}
          </div>

          <div className="flex flex-col gap-2 px-4 py-3">
            <p id="estado-captura" role="status" aria-live="polite" className="sr-only">{textoStatus(etapa)}</p>
            {captura && etapa.tipo === "capturada" && (
              <p className="text-xs text-slate-600">
                {captura.origem === "camera" && captura.horarioDeclarado
                  ? <>Capturada em {formatarInstanteNoDeslocamento(new Date(captura.horarioDeclarado).toISOString(), captura.horarioDeclarado.slice(-6))} (relógio deste aparelho) · {captura.largura} × {captura.altura} px · {formatarBytes(captura.blob.size)}</>
                  : <>{captura.nomeArquivo} · {formatarBytes(captura.blob.size)} · horário de captura lido do EXIF pela API</>}
              </p>
            )}
            {etapa.tipo === "enviando" && (
              <div className="flex items-center gap-2 text-xs text-slate-600">
                <div className="h-1.5 flex-1 overflow-hidden rounded bg-slate-100" role="progressbar" aria-label="Progresso do envio"
                  aria-valuenow={etapa.progresso} aria-valuemin={0} aria-valuemax={100}>
                  <div className="h-full bg-destaque transition-all" style={{ width: `${etapa.progresso}%` }} />
                </div>
                <span className="tabular-nums">{etapa.progresso}%</span>
              </div>
            )}
            {etapa.tipo === "falhou" && captura && (
              <Aviso tom="erro" titulo={etapa.definitiva ? "Fotografia recusada" : "Envio não concluído"}>{etapa.mensagem}</Aviso>
            )}
            {etapa.tipo === "enviada" && (
              <Aviso tom="sucesso" titulo={etapa.repetido ? "Fotografia já registrada" : "Fotografia enviada"}>
                <span className="font-mono text-xs">{etapa.foto.foto_id.slice(0, 8)}</span> · aguardando análise.{" "}
                <Link to={`/fotografias/${etapa.foto.foto_id}`} className="text-destaque underline" onClick={fechar}>Acompanhar análise</Link>
              </Aviso>
            )}
          </div>

          <div className="flex flex-wrap gap-2 border-t border-slate-200 px-4 pb-[max(0.75rem,env(safe-area-inset-bottom))] pt-3">
            {etapa.tipo === "inicial" && (
              <Botao type="button" variante="primario" className={BOTAO_ACAO} onClick={() => void iniciarCamera(sentido)}>
                <Camera aria-hidden className="h-4 w-4" /> Ativar câmera
              </Botao>
            )}
            {etapa.tipo === "ativa" && (
              <>
                <Botao type="button" variante="primario" className={BOTAO_ACAO} onClick={() => void fotografar()} disabled={!videoPronto}>
                  <Camera aria-hidden className="h-4 w-4" /> Fotografar
                </Botao>
                {variasCameras && (
                  <Botao type="button" className={BOTAO_ACAO} onClick={() => void iniciarCamera(sentido === "environment" ? "user" : "environment")}>
                    <SwitchCamera aria-hidden className="h-4 w-4" /> Alternar câmera
                  </Botao>
                )}
              </>
            )}
            {etapa.tipo === "indisponivel" && (
              <Botao type="button" variante="primario" className={BOTAO_ACAO} onClick={() => void iniciarCamera(sentido)}>Tentar novamente</Botao>
            )}
            {(etapa.tipo === "indisponivel" || (etapa.tipo === "inicial" && toque) || (etapa.tipo === "falhou" && !captura)) && (
              <Botao type="button" className={BOTAO_ACAO} onClick={() => entradaAparelho.current?.click()}>{rotuloAparelho}</Botao>
            )}
            {etapa.tipo === "capturada" && (
              <Botao type="button" variante="primario" className={BOTAO_ACAO} onClick={() => void enviar()}>Enviar fotografia</Botao>
            )}
            {etapa.tipo === "falhou" && captura && !etapa.definitiva && (
              <Botao type="button" variante="primario" className={BOTAO_ACAO} onClick={() => void enviar()}>Tentar novamente</Botao>
            )}
            {(etapa.tipo === "capturada" || (etapa.tipo === "falhou" && captura)) && (
              <Botao type="button" className={BOTAO_ACAO} onClick={refazer}>Fotografar novamente</Botao>
            )}
            {etapa.tipo === "enviando" && (
              <Botao type="button" className={BOTAO_ACAO} onClick={() => envioAtual.current?.abort()}>Cancelar envio</Botao>
            )}
            {etapa.tipo === "enviada" && (
              <Botao type="button" variante="primario" className={BOTAO_ACAO} onClick={() => { definirCaptura(null); void iniciarCamera(sentido); }}>
                <Camera aria-hidden className="h-4 w-4" /> Nova captura
              </Botao>
            )}
            {etapa.tipo !== "enviando" && (
              <Botao type="button" variante="fantasma" className={BOTAO_ACAO} onClick={fechar}>{etapa.tipo === "enviada" ? "Fechar" : "Cancelar"}</Botao>
            )}
          </div>
          <input ref={entradaAparelho} type="file" accept={ACEITE_ENTRADA} capture="environment" className="sr-only" tabIndex={-1}
            aria-label="Fotografia da câmera do aparelho" onChange={(e) => { void usarArquivoAparelho(e.target.files); e.target.value = ""; }} />
        </Dialog.Content>
      </Dialog.Portal>
    </Dialog.Root>
  );
}
