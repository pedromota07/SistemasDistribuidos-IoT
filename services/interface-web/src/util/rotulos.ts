// Rótulos e semântica de estados. A cor nunca é a única indicação: todo estado tem texto e ícone.
export type Tom = "neutro" | "sucesso" | "atencao" | "erro" | "info";

export interface RotuloEstado {
  texto: string;
  tom: Tom;
}

export const ESTADO_ANALISE: Record<string, RotuloEstado> = {
  nao_analisada: { texto: "Não analisada", tom: "neutro" },
  pendente: { texto: "Aguardando processamento", tom: "neutro" },
  processando: { texto: "Processando", tom: "info" },
  concluido: { texto: "Concluída", tom: "sucesso" },
  erro: { texto: "Erro", tom: "erro" },
};

export const ESTADO_ARMAZENAMENTO: Record<string, RotuloEstado> = {
  reservado: { texto: "Reservado", tom: "atencao" },
  armazenado: { texto: "Armazenado", tom: "sucesso" },
  erro: { texto: "Falha no armazenamento", tom: "erro" },
};

export const ESTADO_OCR: Record<string, RotuloEstado> = {
  texto_encontrado: { texto: "Texto encontrado", tom: "sucesso" },
  sem_texto: { texto: "Sem texto", tom: "neutro" },
  nao_executado: { texto: "OCR não executado", tom: "neutro" },
  erro: { texto: "Erro no OCR", tom: "erro" },
};

export const MOTIVO_OCR: Record<string, string> = {
  sem_deteccao_relevante: "Nenhum objeto de interesse detectado; o OCR só é executado após uma detecção válida.",
  limite_regioes_ocr: "Região acima do limite de regiões com OCR.",
};

export const FONTE_HORARIO: Record<string, RotuloEstado> = {
  exif_com_fuso: { texto: "EXIF com fuso", tom: "sucesso" },
  exif_sem_fuso: { texto: "EXIF sem fuso", tom: "atencao" },
  ausente: { texto: "Sem horário de captura", tom: "neutro" },
  invalido: { texto: "EXIF inválido", tom: "erro" },
  // Relógio do aparelho, sem a proveniência de um EXIF: não é tratado como captura verificada.
  navegador_declarado: { texto: "Relógio do dispositivo", tom: "neutro" },
};

// Etapa 3: associação ambiental persistida.
export const ESTADO_GRANDEZA: Record<string, RotuloEstado> = {
  correspondencia_encontrada: { texto: "Correspondência encontrada", tom: "sucesso" },
  sem_leitura_na_tolerancia: { texto: "Sem leitura na tolerância", tom: "neutro" },
  horario_nao_utilizavel: { texto: "Horário não utilizável", tom: "atencao" },
};

export const CONFIABILIDADE_HORARIO: Record<string, RotuloEstado> = {
  exif_com_fuso: { texto: "EXIF com fuso", tom: "sucesso" },
  declarado_navegador: { texto: "Relógio do dispositivo", tom: "neutro" },
};

export const MOTIVO_HORARIO: Record<string, string> = {
  horario_sem_fuso: "EXIF sem fuso: não há instante UTC para correlacionar.",
  horario_ausente: "Sem horário de captura.",
  horario_invalido: "Horário de captura inválido.",
  horario_navegador_nao_permitido: "Horário declarado pelo navegador não é correlacionado pela política vigente.",
};

export const VERIFICACAO_INFLUX: Record<string, RotuloEstado> = {
  confirmada: { texto: "Confirmada no InfluxDB", tom: "sucesso" },
  divergente: { texto: "Divergente no InfluxDB", tom: "erro" },
  ausente: { texto: "Ausente no InfluxDB", tom: "atencao" },
  indisponivel: { texto: "InfluxDB indisponível", tom: "erro" },
  destino_nao_configurado: { texto: "Verificação não configurada", tom: "neutro" },
  acesso_recusado: { texto: "Leitura recusada pelo InfluxDB", tom: "erro" },
  sem_snapshot: { texto: "Ainda não calculada", tom: "neutro" },
};

const FALHAS_SINCRONIZACAO: Record<string, RotuloEstado> = {
  destino_nao_configurado: { texto: "Destino InfluxDB não configurado", tom: "atencao" },
  destino_indisponivel: { texto: "InfluxDB de metadados indisponível", tom: "erro" },
  destino_tempo_excedido: { texto: "InfluxDB de metadados indisponível", tom: "erro" },
  acesso_destino_recusado: { texto: "Acesso ao InfluxDB recusado", tom: "erro" },
  leitura_confirmacao_nao_configurada: { texto: "Gravação sem confirmação de leitura", tom: "atencao" },
  acesso_leitura_recusado: { texto: "Leitura de confirmação recusada", tom: "erro" },
  bucket_destino_inexistente: { texto: "Bucket de metadados inexistente ou sem permissão", tom: "erro" },
  bucket_inacessivel_leitura: { texto: "Bucket de metadados inacessível para leitura", tom: "erro" },
};

export function rotuloSincronizacao(estado: string, erro: string | null | undefined, aguardandoJanela = false): RotuloEstado {
  if (estado === "sincronizado") return { texto: "Sincronizado", tom: "sucesso" };
  if (estado === "processando") return { texto: "Sincronizando", tom: "info" };
  if (estado === "nao_enfileirada") return { texto: "Não enfileirada", tom: "neutro" };
  if (estado === "erro") return { texto: "Falha de sincronização", tom: "erro" };
  if (erro && FALHAS_SINCRONIZACAO[erro]) return FALHAS_SINCRONIZACAO[erro];
  if (erro?.startsWith("sensores_")) return { texto: "Sensores indisponíveis", tom: "erro" };
  if (erro && erro !== "reserva_expirada") return { texto: "Falha de sincronização", tom: "erro" };
  return aguardandoJanela ? { texto: "Aguardando leituras", tom: "neutro" } : { texto: "Sincronização pendente", tom: "neutro" };
}

/** Pendente, sem erro e sem associação calculada: dentro da janela de estabilização após a captura. */
export function aguardandoLeituras(item?: { estado: string; erro_codigo?: string | null; estado_associacao?: string | null } | null) {
  return item?.estado === "pendente" && !item.erro_codigo && !item.estado_associacao;
}

export const ESTADO_COMPONENTE: Record<string, RotuloEstado> = {
  saudavel: { texto: "Disponível", tom: "sucesso" },
  indisponivel: { texto: "Indisponível", tom: "erro" },
  nao_configurado: { texto: "Não configurado", tom: "atencao" },
  desconhecido: { texto: "Desconhecido", tom: "neutro" },
};

export const NOME_COMPONENTE: Record<string, string> = {
  api: "API",
  banco_metadados: "Banco de metadados",
  armazenamento_fotografias: "Armazenamento de fotografias",
  origem_sensores: "Origem dos sensores",
  worker_analise: "Worker de análise",
};

export const CAMPO_SENSOR: Record<string, string> = {
  temperature: "Temperatura",
  humidity: "Umidade relativa",
  pressure: "Pressão",
  rssi: "Intensidade do sinal (RSSI)",
};

export const ORIGEM_SENSORES: Record<string, string> = {
  remota: "InfluxDB",
  simulada: "InfluxDB",
};

export const CODIGO_FALHA: Record<string, string> = {
  origem_nao_configurada: "Origem dos sensores não configurada.",
  configuracao_invalida: "Configuração da origem dos sensores inválida.",
  limite_leituras_excedido: "O período tem mais leituras que o limite. Reduza o intervalo.",
  origem_indisponivel: "Origem dos sensores indisponível.",
  tempo_externo_excedido: "A origem dos sensores não respondeu a tempo.",
  acesso_origem_recusado: "A origem dos sensores recusou o acesso.",
  erro_http_origem: "A origem dos sensores respondeu com erro.",
  resposta_externa_invalida: "Resposta inválida da origem dos sensores.",
  erro_parcial_origem: "A origem dos sensores devolveu erro parcial.",
  resultado_ausente: "A tarefa terminou sem resultado gravado.",
  ocr_falhou: "O reconhecimento de texto (OCR) falhou.",
  arquivo_grande: "Arquivo acima de 8 MiB.",
  arquivo_vazio: "Arquivo vazio.",
  formato_nao_suportado: "Formato não aceito. Envie JPEG ou PNG.",
  formato_divergente: "O conteúdo não corresponde à extensão do arquivo.",
  imagem_corrompida: "O arquivo não é uma imagem válida.",
  dimensoes_nao_permitidas: "Dimensões da imagem fora dos limites (até 12.000 px por lado, 40 MP, proporção 10:1).",
  envio_interrompido: "O envio foi interrompido. Tente novamente.",
  multipart_invalido: "Envio malformado.",
  idempotencia_conflitante: "A chave de idempotência já foi usada com outro arquivo.",
  chave_idempotencia_invalida: "Chave de idempotência inválida.",
  registro_pendente: "Registro ainda pendente; tente novamente.",
  fotografia_inexistente: "Fotografia não encontrada.",
  armazenamento_pendente: "Fotografia ainda não armazenada.",
  armazenamento_indisponivel: "Armazenamento temporariamente indisponível.",
  armazenamento_nao_configurado: "Armazenamento de fotografias não configurado.",
  objeto_ausente: "O arquivo original não foi encontrado no armazenamento.",
  inconsistencia_armazenamento: "O arquivo armazenado diverge do registro.",
  horario_declarado_invalido: "Horário de captura informado pelo aparelho em formato inválido.",
  horario_declarado_implausivel: "O relógio deste aparelho diverge do servidor. Ajuste data, hora e fuso e capture novamente.",
  sensores_origem_indisponivel: "InfluxDB de sensores indisponível.",
  sensores_tempo_externo_excedido: "InfluxDB de sensores não respondeu a tempo.",
  sensores_acesso_origem_recusado: "InfluxDB de sensores recusou o acesso.",
  sensores_origem_nao_configurada: "Origem dos sensores não configurada.",
  verificacao_divergente: "Os pontos lidos no InfluxDB divergem do enviado.",
  escrita_recusada: "O InfluxDB recusou a gravação.",
  credencial_reutilizada: "Credencial de metadados reutilizada (sensores ou escrita/leitura iguais); recusada.",
  leitura_confirmacao_nao_configurada: "Pontos enviados; aguardando credencial de leitura para confirmar a persistência.",
  acesso_leitura_recusado: "O InfluxDB recusou a leitura de confirmação.",
  consulta_recusada: "O InfluxDB recusou a consulta de confirmação.",
  bucket_inacessivel_leitura: "Bucket de metadados inexistente ou sem permissão de leitura para a credencial de confirmação.",
  destino_igual_sensores: "Bucket de metadados igual ao de sensores (recusado).",
  fotografia_nao_armazenada: "Fotografia não armazenada.",
  horario_captura_contraditorio: "O arquivo já tem horário de captura EXIF; envie-o pela seleção de arquivos.",
};

export function descreverCodigo(codigo: string | null | undefined) {
  if (!codigo) return null;
  return CODIGO_FALHA[codigo] ?? codigo;
}

export function rotuloVersao(versao: string) {
  return versao.replace(/^yolov8s-coco-tesseract-/, "");
}

export const NOMES_CATEGORIAS = { copo: "Copo", planta_em_vaso: "Planta em vaso", vaso_de_planta: "Vaso de planta" };
