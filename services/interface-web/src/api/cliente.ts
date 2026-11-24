// Cliente HTTP da mesma origem. O token de acesso fica apenas em memória (nunca em localStorage).

export class ErroApi extends Error {
  constructor(
    public estado: number,
    mensagem: string,
    public codigo: string | null = null,
    public identificador: string | null = null,
    public tentarApos: number | null = null,
  ) {
    super(mensagem);
    this.name = "ErroApi";
  }
}

type OuvinteSessao = () => void;

let tokenAtual: string | null = null;
let aoExpirar: OuvinteSessao | null = null;

export function definirToken(token: string | null) {
  tokenAtual = token;
}

export function obterToken() {
  return tokenAtual;
}

export function registrarExpiracao(ouvinte: OuvinteSessao | null) {
  aoExpirar = ouvinte;
}

const MENSAGENS_PADRAO: Record<number, string> = {
  401: "Sessão inválida ou expirada.",
  403: "Seu perfil não tem permissão para esta operação.",
  404: "Registro não encontrado.",
  409: "Conflito com o estado atual do registro.",
  413: "Arquivo acima do limite permitido.",
  415: "Formato de arquivo não aceito.",
  422: "Dados de entrada inválidos.",
  429: "Limite de tentativas atingido.",
  502: "A origem dos dados respondeu de forma inesperada.",
  503: "Serviço temporariamente indisponível.",
  504: "A origem dos dados não respondeu a tempo.",
};

export async function interpretarErro(resposta: Response): Promise<ErroApi> {
  let mensagem = MENSAGENS_PADRAO[resposta.status] ?? `Falha na requisição (HTTP ${resposta.status}).`;
  let codigo: string | null = null;
  let identificador = resposta.headers.get("X-Identificador-Requisicao");
  try {
    const corpo = await resposta.json();
    const detalhe = corpo?.detail;
    if (typeof detalhe === "string") {
      mensagem = detalhe;
    } else if (detalhe && typeof detalhe === "object" && !Array.isArray(detalhe)) {
      codigo = typeof detalhe.codigo === "string" ? detalhe.codigo : null;
      if (typeof detalhe.mensagem === "string") mensagem = detalhe.mensagem;
      if (typeof detalhe.identificador_requisicao === "string") identificador = detalhe.identificador_requisicao;
    }
  } catch {
    // Corpo não JSON: mantém a mensagem padrão do código HTTP.
  }
  const tentarApos = Number(resposta.headers.get("Retry-After")) || null;
  return new ErroApi(resposta.status, mensagem, codigo, identificador, tentarApos);
}

export interface OpcoesRequisicao extends Omit<RequestInit, "body"> {
  corpo?: unknown;
  parametros?: Record<string, string | number | boolean | null | undefined>;
  anonima?: boolean;
}

export function montarUrl(caminho: string, parametros?: OpcoesRequisicao["parametros"]) {
  const busca = new URLSearchParams();
  for (const [chave, valor] of Object.entries(parametros ?? {})) {
    if (valor !== undefined && valor !== null && valor !== "") busca.set(chave, String(valor));
  }
  const texto = busca.toString();
  return texto ? `${caminho}?${texto}` : caminho;
}

export async function requisitar(caminho: string, opcoes: OpcoesRequisicao = {}): Promise<Response> {
  const { corpo, parametros, anonima, headers, ...resto } = opcoes;
  const cabecalhos = new Headers(headers);
  const tokenEnviado = anonima ? null : tokenAtual;
  if (tokenEnviado) cabecalhos.set("Authorization", `Bearer ${tokenEnviado}`);
  let body: BodyInit | undefined;
  if (corpo instanceof FormData) {
    body = corpo;
  } else if (corpo !== undefined) {
    cabecalhos.set("Content-Type", "application/json");
    body = JSON.stringify(corpo);
  }
  const resposta = await fetch(montarUrl(caminho, parametros), {
    ...resto, headers: cabecalhos, body, credentials: "same-origin", cache: "no-store",
  });
  if (!resposta.ok) {
    const erro = await interpretarErro(resposta);
    if (erro.estado === 401 && tokenEnviado && tokenEnviado === tokenAtual) aoExpirar?.();
    throw erro;
  }
  return resposta;
}

export async function requisitarJson<T>(caminho: string, opcoes: OpcoesRequisicao = {}): Promise<T> {
  const resposta = await requisitar(caminho, opcoes);
  return (await resposta.json()) as T;
}

export interface ProgressoEnvio {
  enviados: number;
  total: number;
}

// Upload com progresso real (XMLHttpRequest.upload), mesma origem e mesmo tratamento de erro.
export function enviarComProgresso<T>(
  caminho: string,
  dados: FormData,
  cabecalhos: Record<string, string>,
  aoProgredir: (progresso: ProgressoEnvio) => void,
  sinal?: AbortSignal,
): Promise<{ estado: number; corpo: T }> {
  return new Promise((resolver, rejeitar) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", caminho);
    const tokenEnviado = tokenAtual;
    if (tokenEnviado) xhr.setRequestHeader("Authorization", `Bearer ${tokenEnviado}`);
    for (const [nome, valor] of Object.entries(cabecalhos)) xhr.setRequestHeader(nome, valor);
    xhr.upload.onprogress = (evento) => {
      if (evento.lengthComputable) aoProgredir({ enviados: evento.loaded, total: evento.total });
    };
    xhr.onerror = () => rejeitar(new ErroApi(0, "Falha de rede durante o envio."));
    xhr.onabort = () => rejeitar(new ErroApi(0, "Envio cancelado."));
    xhr.onload = async () => {
      const resposta = new Response(xhr.responseText || null, {
        status: xhr.status,
        headers: { "Content-Type": xhr.getResponseHeader("Content-Type") ?? "application/json",
                   "X-Identificador-Requisicao": xhr.getResponseHeader("X-Identificador-Requisicao") ?? "" },
      });
      if (xhr.status >= 200 && xhr.status < 300) {
        resolver({ estado: xhr.status, corpo: (await resposta.json()) as T });
      } else {
        const erro = await interpretarErro(resposta);
        if (erro.estado === 401 && tokenEnviado && tokenEnviado === tokenAtual) aoExpirar?.();
        rejeitar(erro);
      }
    };
    sinal?.addEventListener("abort", () => xhr.abort());
    xhr.send(dados);
  });
}
