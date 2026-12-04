import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { afterEach, describe, expect, it, vi } from "vitest";
import { App } from "../src/App";
import { ProvedorSessao } from "../src/sessao/ContextoSessao";

type Rota = (url: URL, init: RequestInit) => Response | undefined;

function json(corpo: unknown, estado = 200) {
  return new Response(JSON.stringify(corpo), { status: estado, headers: { "Content-Type": "application/json" } });
}

const ADMIN = { identificador: "11111111-1111-1111-1111-111111111111", nome_usuario: "admin", papel: "administrador", ativo: true, criado_em: "2026-11-01T00:00:00Z", atualizado_em: "2026-11-01T00:00:00Z" };
const CLIENTE = { ...ADMIN, identificador: "22222222-2222-2222-2222-222222222222", nome_usuario: "pessoa", papel: "cliente" };

const RESUMO = {
  gerado_em: new Date().toISOString(), versao_pipeline: "yolov8s-coco-tesseract-v3-ocr-det",
  fotografias: { total: 30, por_estado_armazenamento: { armazenado: 30 }, por_estado_analise: { concluido: 12, pendente: 18 },
    por_fonte_horario: { ausente: 28, exif_com_fuso: 2 }, ultima_enviada_em: "2026-11-24T03:16:30Z" },
  ultimas_tarefas: [], sensores: { origem_configurada: false, origem: null },
};

function montar(rotas: Rota[], caminho = "/") {
  const chamadas: { url: URL; init: RequestInit }[] = [];
  vi.stubGlobal("fetch", vi.fn(async (entrada: string, init: RequestInit = {}) => {
    const url = new URL(entrada, "http://localhost");
    chamadas.push({ url, init });
    for (const rota of rotas) {
      const resposta = rota(url, init);
      if (resposta) return resposta;
    }
    return json({ detail: "não simulado" }, 404);
  }));
  const cliente = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  render(
    <QueryClientProvider client={cliente}>
      <MemoryRouter initialEntries={[caminho]}>
        <ProvedorSessao><App /></ProvedorSessao>
      </MemoryRouter>
    </QueryClientProvider>,
  );
  return chamadas;
}

function rotasLogin(perfil: typeof ADMIN): Rota[] {
  return [
    (url, init) => (url.pathname === "/autenticacao/entrar" && init.method === "POST"
      ? (JSON.parse(String(init.body)).senha === "correta" ? json({ access_token: "tok", token_type: "bearer", expires_in: 900 }) : json({ detail: "Autenticação inválida ou expirada." }, 401))
      : undefined),
    (url) => (url.pathname === "/usuarios/eu" ? json(perfil) : undefined),
    (url) => (url.pathname === "/api/painel/resumo" ? json(RESUMO) : undefined),
  ];
}

async function entrar(senha = "correta") {
  const usuario = userEvent.setup();
  await usuario.type(await screen.findByLabelText("Usuário"), "admin");
  await usuario.type(screen.getByLabelText("Senha"), senha);
  await usuario.click(screen.getByRole("button", { name: "Entrar" }));
  return usuario;
}

afterEach(() => vi.unstubAllGlobals());

describe("autenticação e rotas", () => {
  it("rota privada sem sessão leva ao login e valida o formulário no cliente", async () => {
    montar([], "/sensores");
    const usuario = userEvent.setup();
    await usuario.click(await screen.findByRole("button", { name: "Entrar" }));
    expect(await screen.findByText(/Use de 3 a 64 caracteres/)).toBeInTheDocument();
    expect(screen.getByText("Informe a senha.")).toBeInTheDocument();
  });

  it("credencial inválida mostra erro genérico", async () => {
    montar(rotasLogin(ADMIN));
    await entrar("errada");
    expect(await screen.findByText(/Usuário ou senha inválidos/)).toBeInTheDocument();
  });

  it("administrador entra, vê indicadores reais e menu de administração; sair limpa a sessão", async () => {
    const chamadas = montar(rotasLogin(ADMIN));
    const usuario = await entrar();
    expect(await screen.findByRole("heading", { name: "Visão geral" })).toBeInTheDocument();
    expect(screen.getAllByText("30")).toHaveLength(2);
    expect(screen.getAllByText("12")).toHaveLength(2);
    expect(screen.getByRole("link", { name: /Usuários/ })).toBeInTheDocument();
    expect(screen.getByRole("link", { name: /Estado operacional/ })).toBeInTheDocument();
    expect(screen.getByText("Origem não configurada")).toBeInTheDocument();
    const autorizada = chamadas.find((chamada) => chamada.url.pathname === "/api/painel/resumo");
    expect(new Headers(autorizada!.init.headers).get("Authorization")).toBe("Bearer tok");
    expect(window.localStorage.length + window.sessionStorage.length).toBe(0);
    await usuario.click(screen.getByRole("button", { name: /Sair/ }));
    expect(await screen.findByRole("button", { name: "Entrar" })).toBeInTheDocument();
  });

  it("cliente não vê administração e acesso direto é bloqueado", async () => {
    montar(rotasLogin(CLIENTE), "/contas");
    await entrar();
    expect(await screen.findByText("Acesso restrito")).toBeInTheDocument();
    expect(screen.queryByRole("link", { name: /Usuários/ })).not.toBeInTheDocument();
  });

  it("401 durante o uso encerra a sessão e informa expiração", async () => {
    const rotas = rotasLogin(ADMIN);
    rotas[2] = (url) => (url.pathname === "/api/painel/resumo" ? json({ detail: "Autenticação inválida ou expirada." }, 401) : undefined);
    montar(rotas);
    await entrar();
    expect(await screen.findByText("Sessão expirada")).toBeInTheDocument();
  });
});

describe("estados factuais", () => {
  it("sensores sem origem configurada mostram o motivo real", { timeout: 30000 }, async () => {
    montar([...rotasLogin(CLIENTE), (url) => (url.pathname === "/api/sensores/leituras"
      ? json({ detail: { codigo: "origem_nao_configurada", mensagem: "Consulta à origem não concluída.", identificador_requisicao: "r1" } }, 503)
      : undefined)], "/sensores");
    await entrar();
    expect(await screen.findByText("Origem dos sensores não configurada.", undefined, { timeout: 15000 })).toBeInTheDocument();
    expect(screen.getByText(/HTTP 503 · origem_nao_configurada · requisição r1/)).toBeInTheDocument();
  });

  it("galeria vazia e botão de envio só para administrador", async () => {
    const pagina = { itens: [], proximo_cursor: null, limite: 24, ordenacao: "enviada_em", versao_pipeline: "v3" };
    montar([...rotasLogin(CLIENTE), (url) => (url.pathname === "/api/fotografias" ? json(pagina) : undefined)], "/fotografias");
    await entrar();
    expect(await screen.findByText("Nenhuma fotografia encontrada")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Enviar fotografias/ })).not.toBeInTheDocument();
  });

  it("histórico sem origem lista fotos sem correlacionar", { timeout: 30000 }, async () => {
    const foto = { foto_id: "33333333-3333-3333-3333-333333333333", usuario_id: ADMIN.identificador, mime: "image/jpeg", tamanho_bytes: 10, largura: 4, altura: 3,
      enviada_em: "2026-11-20T12:00:00Z", fonte_horario: "ausente", capturada_em_local: null, offset_captura: null, capturada_em_utc: null,
      estado_armazenamento: "armazenado", estado_analise: "concluido", quantidade_deteccoes: 0, texto_ocr_encontrado: false, versoes_disponiveis: [], arquivo: "/x" };
    montar([...rotasLogin(CLIENTE), (url) => (url.pathname === "/api/historico-integrado" ? json({
      inicio: "2026-11-20T00:00:00Z", fim: "2026-11-21T00:00:00Z", tolerancia_segundos: 600, regra_correlacao: "r",
      sensores: { estado: "nao_configurado", codigo: "origem_nao_configurada", origem: null, consulta: null },
      fotografias: [], fotografias_truncadas: false, fotografias_sem_horario_confiavel: [foto], fotografias_sem_horario_truncadas: false,
      correspondencias: [], identificador_requisicao: "h1" }) : undefined)], "/historico");
    await entrar();
    expect(await screen.findByText("Origem dos sensores não configurada", undefined, { timeout: 15000 })).toBeInTheDocument();
    expect(screen.getByText("Nenhuma fotografia capturada no período")).toBeInTheDocument();
    await waitFor(() => expect(screen.getByText("33333333")).toBeInTheDocument());
  });
  it("detalhe mostra o resultado histórico escolhido pela API, sem seletor de versão, e o reprocessamento à parte", { timeout: 30000 }, async () => {
    const id = "66666666-6666-6666-6666-666666666666";
    const foto = { foto_id: id, usuario_id: ADMIN.identificador, mime: "image/jpeg", tamanho_bytes: 10, largura: 4, altura: 3,
      enviada_em: "2026-11-20T12:00:00Z", fonte_horario: "ausente", capturada_em_local: null, offset_captura: null, capturada_em_utc: null,
      estado_armazenamento: "armazenado", estado_analise: "concluido", versao_objeto: null, arquivo: `/api/fotografias/${id}/arquivo` };
    const analise = { foto_id: id, estado_analise: "concluido", estado_armazenamento: "armazenado", versao_pipeline: "yolov8s-coco-tesseract-v2",
      versoes_disponiveis: ["yoloworld-s-categorias-r2-ocr-det", "yolov8s-coco-tesseract-v2"], reprocessamento: "processando",
      tarefa: { estado: "concluido", tentativas: 1, maximo_tentativas: 3, criado_em: "2026-11-20T12:00:00Z", iniciado_em: "2026-11-20T12:00:01Z",
        concluido_em: "2026-11-20T12:00:02Z", proxima_execucao: null, erro_codigo: null, reserva_expirada: false },
      resultado: { modelo: "yolov8s.pt", limiar_confianca: 0.35, tamanho_inferencia: 640, classes_interesse: ["cup", "vase", "potted plant"],
        largura: 4, altura: 3, estado_ocr: "nao_executado", motivo_ocr: "sem_deteccao_relevante", texto_ocr: null, idiomas_ocr: null,
        versao_tesseract: null, duracao_ms: 812, concluido_em: "2026-11-20T12:00:02Z", deteccoes: [] } };
    const chamadas = montar([...rotasLogin(CLIENTE),
      (url) => (url.pathname === `/api/fotografias/${id}` ? json(foto) : undefined),
      (url) => (url.pathname === `/api/fotografias/${id}/analise` ? json(analise) : undefined)], `/fotografias/${id}`);
    await entrar();
    expect(await screen.findByText("Reprocessamento em andamento", undefined, { timeout: 15000 })).toBeInTheDocument();
    expect(screen.getByText("Nenhum objeto de interesse reconhecido")).toBeInTheDocument();
    expect(screen.getByRole("heading", { name: "Detecções (0)" })).toBeInTheDocument();
    expect(screen.getAllByText("Concluída").length).toBeGreaterThan(0);
    expect(screen.queryByText("Aguardando processamento")).not.toBeInTheDocument();
    expect(screen.queryByText("Versão do pipeline")).not.toBeInTheDocument();
    expect(screen.queryByRole("combobox")).not.toBeInTheDocument();
    expect(screen.getByText("Modelo e configuração")).toBeInTheDocument();
    expect(screen.getByText("Nenhum objeto de interesse detectado; o OCR só é executado após uma detecção válida.")).toBeInTheDocument();
    const consultas = chamadas.filter(({ url }) => url.pathname.endsWith("/analise"));
    expect(consultas.length).toBeGreaterThan(0);
    expect(consultas.every(({ url, init }) => !url.searchParams.has("versao_pipeline") && (init.method ?? "GET") === "GET")).toBe(true);
  });
});
