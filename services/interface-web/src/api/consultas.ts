import { keepPreviousData, useInfiniteQuery, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { ErroApi, requisitarJson } from "./cliente";
import type {
  AlteracaoUsuario, Analise, AssociacaoAmbiental, CriacaoUsuario, EstadoAnalise, EstadoArmazenamento, EstadoSistema, Fotografia,
  HistoricoIntegrado, PaginaFotografias, PaginaUsuarios, RespostaSensores, ResumoPainel, Usuario,
} from "./tipos";

const ESTADOS_TERMINAIS: EstadoAnalise[] = ["concluido", "erro"];
export const INTERVALO_ACOMPANHAMENTO_MS = 4000;
export const LIMITE_ACOMPANHAMENTO_MS = 10 * 60 * 1000;

export function usePerfil(habilitado: boolean) {
  return useQuery({
    queryKey: ["perfil"],
    queryFn: () => requisitarJson<Usuario>("/usuarios/eu"),
    enabled: habilitado,
    staleTime: 60_000,
  });
}

export function useResumoPainel() {
  return useQuery({
    queryKey: ["painel", "resumo"],
    queryFn: () => requisitarJson<ResumoPainel>("/api/painel/resumo"),
    refetchInterval: 30_000,
  });
}

export interface FiltrosFotografias {
  ordenar: "enviada_em" | "capturada_em_utc";
  estado_analise?: EstadoAnalise | "";
  estado_armazenamento?: EstadoArmazenamento | "";
  inicio?: string;
  fim?: string;
}

// Galeria compartilhada entre aparelhos: polling moderado só com a aba visível
// (o TanStack Query suspende o intervalo em segundo plano) e nova consulta ao voltar à aba.
export const INTERVALO_GALERIA_MS = 15_000;

export function useFotografias(filtros: FiltrosFotografias, limite = 24) {
  return useInfiniteQuery({
    queryKey: ["fotografias", filtros, limite],
    queryFn: ({ pageParam }) =>
      requisitarJson<PaginaFotografias>("/api/fotografias", {
        parametros: { ...filtros, limite, cursor: pageParam ?? undefined },
      }),
    initialPageParam: null as string | null,
    getNextPageParam: (ultima) => ultima.proximo_cursor,
    placeholderData: keepPreviousData,
    refetchInterval: (consulta) => (consulta.state.error ? false : INTERVALO_GALERIA_MS),
    refetchIntervalInBackground: false,
    refetchOnWindowFocus: true,
    refetchOnReconnect: true,
  });
}

export const INTERVALO_ARMAZENAMENTO_MS = 4000;

export function useFotografia(fotoId: string) {
  return useQuery({
    queryKey: ["fotografia", fotoId],
    queryFn: () => requisitarJson<Fotografia>(`/api/fotografias/${fotoId}`),
    // Enviada há pouco por outro aparelho: acompanha até o armazenamento ser confirmado (ou falhar).
    refetchInterval: (consulta) => (consulta.state.data?.estado_armazenamento === "reservado" ? INTERVALO_ARMAZENAMENTO_MS : false),
  });
}

// Associação ambiental persistida: acompanha enquanto não há estado final (pendente/processando).
export const INTERVALO_ASSOCIACAO_MS = 15_000;

export function useAssociacaoAmbiental(fotoId: string, habilitada: boolean) {
  return useQuery({
    queryKey: ["associacao", fotoId],
    queryFn: () => requisitarJson<AssociacaoAmbiental>(`/api/fotografias/${fotoId}/associacao-ambiental`,
      { parametros: { verificar_influx: true } }),
    enabled: habilitada,
    refetchInterval: (consulta) => {
      const estado = consulta.state.data?.sincronizacao.estado;
      return estado === "pendente" || estado === "processando" ? INTERVALO_ASSOCIACAO_MS : false;
    },
  });
}

// Acompanha a análise por polling limitado até estado terminal (ou até o limite de tempo).
export function useAnalise(fotoId: string, inicioAcompanhamento: number) {
  return useQuery({
    queryKey: ["analise", fotoId],
    queryFn: () =>
      requisitarJson<Analise>(`/api/fotografias/${fotoId}/analise`),
    refetchInterval: (consulta) => {
      const dados = consulta.state.data;
      if (!dados || consulta.state.error) return false;
      if (dados.estado_armazenamento === "erro") return false;
      // Resultado concluído com reprocessamento em curso: segue consultando até a nova tarefa terminar.
      if (ESTADOS_TERMINAIS.includes(dados.estado_analise) && !dados.reprocessamento) return false;
      // Sem tarefa não há o que acompanhar: nenhuma inferência é disparada pela consulta.
      if (dados.tarefa === null && dados.estado_armazenamento === "armazenado") return false;
      if (Date.now() - inicioAcompanhamento > LIMITE_ACOMPANHAMENTO_MS) return false;
      return INTERVALO_ACOMPANHAMENTO_MS;
    },
  });
}

export function useLeiturasSensores(inicio: string, fim: string, atualizarMs: number | false,
  horasRecentes: number | null, resolucao: "auto" | "bruta" | "agregada") {
  return useQuery({
    queryKey: ["sensores", inicio, fim, horasRecentes, resolucao],
    queryFn: ({ signal }) => {
      const agora = Date.now();
      const intervalo = horasRecentes === null ? { inicio, fim } : {
        inicio: new Date(agora - horasRecentes * 3600_000).toISOString(), fim: new Date(agora).toISOString(),
      };
      return requisitarJson<RespostaSensores>("/api/sensores/leituras", {
        signal, parametros: { ...intervalo, resolucao: resolucao === "auto" ? undefined : resolucao },
      });
    },
    refetchInterval: (consulta) => consulta.state.fetchStatus === "idle" ? atualizarMs : false,
    retry: (tentativas, erro) => !(erro instanceof ErroApi && [401, 403, 422, 503].includes(erro.estado)) && tentativas < 1,
  });
}

export function useMonitoramentoAmbiental(habilitado: boolean) {
  return useQuery({
    queryKey: ["sensores", "monitoramento-recente"],
    queryFn: ({ signal }) => {
      const agora = Date.now();
      return requisitarJson<RespostaSensores>("/api/sensores/leituras", {
        signal, parametros: { inicio: new Date(agora - 15 * 60_000).toISOString(),
          fim: new Date(agora).toISOString(), resolucao: "bruta" },
      });
    },
    enabled: habilitado,
    refetchInterval: 5_000,
    refetchIntervalInBackground: false,
    retry: false,
  });
}

export function useHistoricoIntegrado(inicio: string | null, fim: string | null, tolerancia: number) {
  return useQuery({
    queryKey: ["historico", inicio, fim, tolerancia],
    queryFn: () =>
      requisitarJson<HistoricoIntegrado>("/api/historico-integrado", {
        parametros: { inicio, fim, tolerancia_segundos: tolerancia },
      }),
    enabled: Boolean(inicio && fim),
    retry: false,
  });
}

export function useUsuarios(filtros: { papel?: string; ativo?: string }) {
  return useInfiniteQuery({
    queryKey: ["usuarios", filtros],
    queryFn: ({ pageParam }) =>
      requisitarJson<PaginaUsuarios>("/usuarios", {
        parametros: { limite: 50, cursor: pageParam ?? undefined, papel: filtros.papel, ativo: filtros.ativo },
      }),
    initialPageParam: null as string | null,
    getNextPageParam: (ultima) => ultima.proximo_cursor,
  });
}

export function useCriarUsuario() {
  const cliente = useQueryClient();
  return useMutation({
    mutationFn: (dados: CriacaoUsuario) => requisitarJson<Usuario>("/usuarios", { method: "POST", corpo: dados }),
    onSuccess: () => cliente.invalidateQueries({ queryKey: ["usuarios"] }),
  });
}

export function useAlterarUsuario() {
  const cliente = useQueryClient();
  return useMutation({
    mutationFn: ({ identificador, dados }: { identificador: string; dados: AlteracaoUsuario }) =>
      requisitarJson<Usuario>(`/usuarios/${identificador}`, { method: "PATCH", corpo: dados }),
    onSuccess: () => cliente.invalidateQueries({ queryKey: ["usuarios"] }),
  });
}

export function useEstadoSistema() {
  return useQuery({
    queryKey: ["sistema", "estado"],
    queryFn: () => requisitarJson<EstadoSistema>("/api/sistema/estado"),
    refetchInterval: 30_000,
  });
}
