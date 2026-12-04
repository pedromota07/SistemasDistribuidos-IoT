// Rótulos e semântica de estados. A cor nunca é a única indicação: todo estado tem texto e ícone.
export type Tom = "neutro" | "sucesso" | "atencao" | "erro" | "info";

export interface RotuloEstado {
  texto: string;
  tom: Tom;
}

export const ESTADO_ANALISE: Record<string, RotuloEstado> = {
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
  sem_deteccao_relevante: "Nenhuma classe de interesse detectada nesta versão do pipeline.",
  limite_regioes_ocr: "Região acima do limite de regiões com OCR.",
};

export const FONTE_HORARIO: Record<string, RotuloEstado> = {
  exif_com_fuso: { texto: "EXIF com fuso", tom: "sucesso" },
  exif_sem_fuso: { texto: "EXIF sem fuso", tom: "atencao" },
  ausente: { texto: "Sem horário de captura", tom: "neutro" },
  invalido: { texto: "EXIF inválido", tom: "erro" },
  // Relógio do aparelho, sem a proveniência de um EXIF: não é tratado como captura verificada.
  navegador_declarado: { texto: "Declarado pelo navegador", tom: "atencao" },
};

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
  remota: "Remota (InfluxDB do laboratório)",
  simulada: "Simulada (InfluxDB local)",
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
  horario_captura_contraditorio: "O arquivo já tem horário de captura EXIF; envie-o pela seleção de arquivos.",
};

export function descreverCodigo(codigo: string | null | undefined) {
  if (!codigo) return null;
  return CODIGO_FALHA[codigo] ?? codigo;
}

export function rotuloVersao(versao: string) {
  return versao.replace(/^yolov8s-coco-tesseract-/, "");
}
