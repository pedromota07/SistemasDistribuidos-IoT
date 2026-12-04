import { NOMES_CATEGORIAS } from "../util/rotulos";
import { useEffect, useMemo, useRef, useState } from "react";
import type { Deteccao } from "../api/tipos";
import {
  aplicarOrientacaoCanvas, dimensoesOrientadas, orientarCaixa, type Dimensoes,
} from "../util/orientacao";

const CORES = ["#0f766e", "#b45309", "#7c3aed", "#be123c", "#1d4ed8", "#4d7c0f"];

export function corDeteccao(indice: number) {
  return CORES[indice % CORES.length];
}

interface Propriedades {
  blob: Blob;
  orientacao: number;
  /** Dimensões dos pixels armazenados (registradas pela API/worker). */
  original: Dimensoes;
  deteccoes: Deteccao[];
  selecionada: number | null;
  aoSelecionar: (indice: number | null) => void;
  descricao: string;
}

/**
 * Desenha a imagem crua (sem a rotação automática do navegador) aplicando a orientação EXIF, e as caixas
 * YOLO com a mesma transformação. As caixas ficam em SVG por cima, em coordenadas da imagem orientada,
 * então acompanham qualquer proporção/redimensionamento do contêiner.
 */
export function VisualizadorAnalise({ blob, orientacao, original, deteccoes, selecionada, aoSelecionar, descricao }: Propriedades) {
  const canvas = useRef<HTMLCanvasElement | null>(null);
  const [falha, definirFalha] = useState(false);
  const exibidas = dimensoesOrientadas(original, orientacao);

  useEffect(() => {
    let cancelado = false;
    definirFalha(false);
    (async () => {
      let bitmap: ImageBitmap | null = null;
      try {
        bitmap = await createImageBitmap(blob, { imageOrientation: "none" } as ImageBitmapOptions);
        if (cancelado || !canvas.current) return;
        const alvo = canvas.current;
        alvo.width = exibidas.largura;
        alvo.height = exibidas.altura;
        const contexto = alvo.getContext("2d");
        if (!contexto) return;
        // Se o navegador já tiver aplicado a orientação (dimensões trocadas), não aplica de novo.
        const jaOrientado = orientacao >= 5 && bitmap.width === original.altura && bitmap.height === original.largura
          && original.largura !== original.altura;
        contexto.save();
        if (!jaOrientado) aplicarOrientacaoCanvas(contexto, original, orientacao);
        contexto.drawImage(bitmap, 0, 0);
        contexto.restore();
      } catch {
        if (!cancelado) definirFalha(true);
      } finally {
        bitmap?.close();
      }
    })();
    return () => {
      cancelado = true;
    };
  }, [blob, orientacao, original.largura, original.altura, exibidas.largura, exibidas.altura]);

  const caixas = useMemo(() => deteccoes.map((deteccao) => ({
    deteccao, caixa: orientarCaixa(deteccao.caixa, original, orientacao),
  })), [deteccoes, original, orientacao]);
  const espessura = Math.max(2, Math.round(Math.max(exibidas.largura, exibidas.altura) / 300));

  if (falha) {
    return <p className="p-6 text-sm text-red-700">Não foi possível decodificar a imagem neste navegador.</p>;
  }

  return (
    <figure className="mx-auto w-full" style={{ maxWidth: exibidas.largura }}>
      <div className="relative">
        <canvas ref={canvas} role="img" aria-label={descricao} className="block h-auto w-full bg-slate-100" />
        <svg viewBox={`0 0 ${exibidas.largura} ${exibidas.altura}`} className="absolute inset-0 h-full w-full" aria-hidden="false">
          <title>Caixas de detecção</title>
          {caixas.map(({ deteccao, caixa }) => {
            const ativa = selecionada === null || selecionada === deteccao.indice;
            const cor = corDeteccao(deteccao.indice);
            return (
              <g key={deteccao.indice} opacity={ativa ? 1 : 0.35} style={{ cursor: "pointer" }}
                onClick={() => aoSelecionar(selecionada === deteccao.indice ? null : deteccao.indice)}>
                <rect x={caixa.x_min} y={caixa.y_min} width={caixa.x_max - caixa.x_min} height={caixa.y_max - caixa.y_min}
                  fill="transparent" stroke={cor} strokeWidth={selecionada === deteccao.indice ? espessura * 2 : espessura} />
                <text x={caixa.x_min + espessura} y={Math.max(caixa.y_min - espessura * 2, espessura * 8)}
                  fill="#fff" stroke={cor} strokeWidth={espessura * 3} paintOrder="stroke"
                  fontSize={espessura * 7} fontFamily="ui-sans-serif, system-ui" fontWeight={600}>
                  #{deteccao.indice} {deteccao.categoria ? NOMES_CATEGORIAS[deteccao.categoria] : deteccao.classe} {deteccao.confianca.toFixed(2)}
                </text>
              </g>
            );
          })}
        </svg>
      </div>
      {orientacao !== 1 && (
        <figcaption className="mt-1 text-xs text-slate-500">Orientação EXIF {orientacao} aplicada à imagem e às caixas.</figcaption>
      )}
    </figure>
  );
}
