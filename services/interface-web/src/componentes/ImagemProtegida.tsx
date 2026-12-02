import { useQuery } from "@tanstack/react-query";
import { ImageOff } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { ErroApi, requisitar } from "../api/cliente";
import { lerOrientacaoExif } from "../util/orientacao";

export interface ArquivoFotografia {
  blob: Blob;
  orientacao: number;
}

// Bytes originais pelo endpoint autenticado (nunca URL pública do bucket). Mantidos em cache curto.
export function useArquivoFotografia(fotoId: string, habilitado = true) {
  return useQuery({
    queryKey: ["arquivo", fotoId],
    queryFn: async (): Promise<ArquivoFotografia> => {
      const resposta = await requisitar(`/api/fotografias/${fotoId}/arquivo`);
      const blob = await resposta.blob();
      return { blob, orientacao: lerOrientacaoExif(await blob.arrayBuffer()) };
    },
    enabled: habilitado,
    staleTime: 5 * 60_000,
    gcTime: 2 * 60_000,
    // Só indisponibilidade transitória (503/504/rede) é repetida, uma vez.
    retry: (tentativas, erro) => tentativas < 1 && (!(erro instanceof ErroApi) || erro.estado === 0 || erro.estado >= 503),
    retryDelay: 1500,
  });
}

/** URL de objeto revogada ao desmontar ou trocar de blob. */
export function useUrlObjeto(blob: Blob | undefined) {
  const [url, definirUrl] = useState<string | null>(null);
  useEffect(() => {
    if (!blob) return undefined;
    const criada = URL.createObjectURL(blob);
    definirUrl(criada);
    return () => {
      URL.revokeObjectURL(criada);
      definirUrl(null);
    };
  }, [blob]);
  return url;
}

/** Só carrega quando entra na área visível: a galeria não baixa todos os originais de uma vez. */
function useVisivel<T extends Element>() {
  const ref = useRef<T | null>(null);
  const [visivel, definirVisivel] = useState(typeof IntersectionObserver === "undefined");
  useEffect(() => {
    if (visivel || !ref.current) return undefined;
    const observador = new IntersectionObserver((entradas) => {
      if (entradas.some((entrada) => entrada.isIntersecting)) {
        definirVisivel(true);
        observador.disconnect();
      }
    }, { rootMargin: "200px" });
    observador.observe(ref.current);
    return () => observador.disconnect();
  }, [visivel]);
  return { ref, visivel };
}

export function MiniaturaProtegida({ fotoId, descricao, armazenada }: { fotoId: string; descricao: string; armazenada: boolean }) {
  const { ref, visivel } = useVisivel<HTMLDivElement>();
  const arquivo = useArquivoFotografia(fotoId, visivel && armazenada);
  const url = useUrlObjeto(arquivo.data?.blob);
  return (
    <div ref={ref} className="flex aspect-[4/3] items-center justify-center overflow-hidden bg-slate-100">
      {url ? (
        // A miniatura usa a orientação do navegador (from-image), como a foto é vista normalmente.
        <img src={url} alt={descricao} className="h-full w-full object-cover" loading="lazy" decoding="async" />
      ) : arquivo.isError || !armazenada ? (
        <span className="flex flex-col items-center gap-1 text-xs text-slate-500">
          <ImageOff aria-hidden className="h-5 w-5" /> {armazenada ? "Imagem indisponível" : "Não armazenada"}
        </span>
      ) : (
        <span className="h-full w-full animate-pulse bg-slate-200" aria-label="Carregando imagem" />
      )}
    </div>
  );
}
