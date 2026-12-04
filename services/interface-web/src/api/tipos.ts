// Tipos gerados do OpenAPI (npm run tipos-api). Só as rotas sem response_model são descritas à mão
// abaixo, espelhando exatamente services/auth-api/auth_service/rotas_painel.py.
import type { components } from "./esquema";

type Esquemas = components["schemas"];

export type Usuario = Esquemas["UsuarioPublico"];
export type PaginaUsuarios = Esquemas["PaginaUsuarios"];
export type CriacaoUsuario = Esquemas["CriacaoUsuario"];
export type AlteracaoUsuario = Esquemas["AlteracaoUsuario"];
export type Fotografia = Esquemas["FotografiaPublica"];
export type ItemFotografia = Esquemas["ItemFotografia"];
export type PaginaFotografias = Esquemas["PaginaFotografias"];
export type Analise = Esquemas["AnalisePublica"];
export type ResultadoAnalise = Esquemas["ResultadoPublico"];
export type Deteccao = Esquemas["DeteccaoPublica"];
export type Tarefa = Esquemas["TarefaPublica"];
export type RespostaSensores = Esquemas["RespostaSensores"];
export type LeituraSensor = Esquemas["LeituraSensor"];

export type EstadoAnalise = Analise["estado_analise"];
export type EstadoArmazenamento = Fotografia["estado_armazenamento"];
export type EstadoOcr = ResultadoAnalise["estado_ocr"];
export type Papel = Usuario["papel"];

export interface RespostaLogin {
  access_token: string;
  token_type: "bearer";
  expires_in: number;
}

export interface TarefaRecente {
  foto_id: string;
  versao_pipeline: string;
  estado: EstadoAnalise;
  tentativas: number;
  erro_codigo: string | null;
  criado_em: string;
  concluido_em: string | null;
  atualizado_em: string;
}

export interface ResumoPainel {
  gerado_em: string;
  versao_pipeline: string;
  fotografias: {
    total: number;
    por_estado_armazenamento: Partial<Record<EstadoArmazenamento, number>>;
    por_estado_analise: Partial<Record<EstadoAnalise, number>>;
    por_fonte_horario: Partial<Record<Fotografia["fonte_horario"], number>>;
    ultima_enviada_em: string | null;
  };
  ultimas_tarefas: TarefaRecente[];
  sensores: { origem_configurada: boolean; origem: "remota" | "simulada" | string | null };
}

export interface LeituraCorrelacionada {
  instante: string;
  valor: number | null;
  marcadores: Record<string, string | null>;
  diferenca_segundos: number;
}

export type ConfiabilidadeHorario = "exif_com_fuso" | "declarado_navegador";

export interface Correspondencia {
  foto_id: string;
  leituras: Record<string, LeituraCorrelacionada | null>;
  campos_sem_correspondencia: string[];
  instante_referencia: string | null;
  confiabilidade_horario: ConfiabilidadeHorario | null;
}

export type EstadoSincronizacao = "nao_enfileirada" | "pendente" | "processando" | "sincronizado" | "erro";

export interface SincronizacaoFoto {
  estado: EstadoSincronizacao;
  erro_codigo: string | null;
  estado_associacao: EstadoAssociacao | null;
}

export interface PoliticaTemporal {
  versao: string;
  tolerancia_segundos: number;
  correlacionar_horario_navegador: boolean;
  espera_estabilizacao_segundos: number;
}

// Contrato de GET /api/fotografias/{id}/associacao-ambiental (auth_service/rotas_associacao.py).
export type EstadoAssociacao = "associada" | "sem_correspondencia" | "horario_nao_utilizavel";
export type EstadoGrandeza = "correspondencia_encontrada" | "sem_leitura_na_tolerancia" | "horario_nao_utilizavel";

export interface GrandezaAssociada {
  estado: EstadoGrandeza;
  campo: string;
  sensor_id?: string | null;
  unidade?: string | null;
  instante_leitura?: string;
  valor?: number;
  diferenca_segundos?: number;
}

export interface SnapshotAssociacao {
  versao_politica: string;
  regra: string;
  tolerancia_segundos: number;
  foto: { foto_id: string; sha256: string; referencia: string; fonte_horario: Fotografia["fonte_horario"]; enviada_em: string };
  horario: { utilizavel: boolean; instante_referencia: string | null; confiabilidade: ConfiabilidadeHorario | null; motivo: string | null };
  estado: EstadoAssociacao;
  origem_leituras: string | null;
  grandezas: Record<"temperatura" | "umidade" | "pressao", GrandezaAssociada>;
  instante_ponto: string;
  base_instante_ponto: "captura" | "recebimento";
}

export interface ResumoSincronizacao {
  versao_politica: string;
  estado: EstadoSincronizacao;
  tentativas: number;
  erro_codigo: string | null;
  proxima_execucao: string | null;
  calculado_em: string | null;
  sincronizado_em: string | null;
  criado_em: string | null;
}

export interface AssociacaoAmbiental {
  foto_id: string;
  politica: PoliticaTemporal;
  horario: { fonte_horario: Fotografia["fonte_horario"]; utilizavel: boolean; instante_referencia: string | null;
             confiabilidade: ConfiabilidadeHorario | null; motivo: string | null; enviada_em: string };
  sincronizacao: ResumoSincronizacao & { destino_configurado: boolean };
  associacao: SnapshotAssociacao | null;
  persistencia_influx: { verificacao: "confirmada" | "divergente" | "ausente" | "indisponivel" | "destino_nao_configurado" | "acesso_recusado" | "sem_snapshot";
                         codigo: string | null } | null;
  versoes_anteriores: ResumoSincronizacao[];
}

export interface HistoricoIntegrado {
  inicio: string;
  fim: string;
  tolerancia_segundos: number;
  regra_correlacao: string;
  sensores: {
    estado: "disponivel" | "indisponivel" | "nao_configurado";
    codigo: string | null;
    origem: string | null;
    consulta: RespostaSensores | null;
  };
  fotografias: ItemFotografia[];
  fotografias_truncadas: boolean;
  fotografias_sem_horario_confiavel: ItemFotografia[];
  fotografias_sem_horario_truncadas: boolean;
  correspondencias: Correspondencia[];
  politica_horario?: { correlacionar_horario_navegador: boolean; persistencia: PoliticaTemporal };
  sincronizacao?: { disponivel: boolean; versao_politica: string; fotos: Record<string, SincronizacaoFoto> };
  identificador_requisicao: string;
}

export type EstadoComponente = "saudavel" | "indisponivel" | "nao_configurado" | "desconhecido";

export interface Componente {
  estado: EstadoComponente;
  verificado_em: string;
  origem?: string | null;
  ultima_conclusao_em?: string | null;
  tarefas_na_fila?: number | null;
  tarefas_com_erro?: number | null;
  versao_pipeline?: string;
}

export interface EstadoSistema {
  verificado_em: string;
  intervalo_cache_segundos: number;
  componentes: Record<string, Componente>;
}
