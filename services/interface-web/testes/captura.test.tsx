// Etapa 2: captura pela câmera, seleção de arquivos, envio com progresso/idempotência e galeria.
// A câmera, o canvas e o XMLHttpRequest são simulados: nenhuma webcam física é necessária.
import { QueryClient, QueryClientProvider, focusManager } from "@tanstack/react-query";
import { act, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import type { ReactNode } from "react";
import { MemoryRouter } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { App } from "../src/App";
import { INTERVALO_GALERIA_MS } from "../src/api/consultas";
import { CapturaCamera } from "../src/componentes/CapturaCamera";
import { EnvioFotografias } from "../src/componentes/EnvioFotografias";
import { ProvedorSessao } from "../src/sessao/ContextoSessao";
import { MENSAGEM_HEIF, detectarFormato, validarArquivo, verificarArquivo } from "../src/util/arquivos";
import { classificarErroCamera } from "../src/util/camera";
import { formatarInstanteNoDeslocamento, instanteLocalRfc3339 } from "../src/util/datas";

const JPEG = new Uint8Array([0xff, 0xd8, 0xff, 0xe0, 0, 16, 0x4a, 0x46, 0x49, 0x46, 0, 1, 1, 0, 0, 1]);
const PNG = new Uint8Array([0x89, 0x50, 0x4e, 0x47, 0x0d, 0x0a, 0x1a, 0x0a, 0, 0, 0, 13, 0x49, 0x48, 0x44, 0x52]);
const HEIC = new Uint8Array([0, 0, 0, 24, 0x66, 0x74, 0x79, 0x70, 0x68, 0x65, 0x69, 0x63, 0, 0, 0, 0]);
const FOTO_ID = "44444444-4444-4444-4444-444444444444";

function fotoPublica(extra: Record<string, unknown> = {}) {
  return {
    foto_id: FOTO_ID, usuario_id: "11111111-1111-1111-1111-111111111111", mime: "image/jpeg", tamanho_bytes: 16,
    sha256: "a".repeat(64), largura: 1280, altura: 720, enviada_em: "2026-12-02T17:03:30Z",
    fonte_horario: "navegador_declarado", capturada_em_local: null, offset_captura: null, capturada_em_utc: null,
    captura_declarada_utc: "2026-12-02T17:03:21.120Z", offset_captura_declarada: "-03:00",
    estado_armazenamento: "armazenado", estado_analise: "pendente", versao_objeto: null, arquivo: `/api/fotografias/${FOTO_ID}/arquivo`,
    ...extra,
  };
}

// ---------- XMLHttpRequest simulado (upload com progresso real do componente) ----------
class XhrFalso {
  static instancias: XhrFalso[] = [];
  cabecalhos: Record<string, string> = {};
  corpo: FormData | null = null;
  metodo = "";
  url = "";
  status = 0;
  responseText = "";
  upload: { onprogress: ((evento: { lengthComputable: boolean; loaded: number; total: number }) => void) | null } = { onprogress: null };
  onload: (() => void) | null = null;
  onerror: (() => void) | null = null;
  onabort: (() => void) | null = null;
  open(metodo: string, url: string) { this.metodo = metodo; this.url = url; }
  setRequestHeader(nome: string, valor: string) { this.cabecalhos[nome] = valor; }
  getResponseHeader(nome: string) { return nome === "Content-Type" ? "application/json" : null; }
  send(corpo: FormData) { this.corpo = corpo; XhrFalso.instancias.push(this); }
  abort() { this.onabort?.(); }
  progredir(enviados: number, total: number) { this.upload.onprogress?.({ lengthComputable: true, loaded: enviados, total }); }
  responder(status: number, corpo: unknown) { this.status = status; this.responseText = JSON.stringify(corpo); this.onload?.(); }
  falharRede() { this.onerror?.(); }
}

// ---------- Câmera e canvas simulados ----------
function fluxoFalso(sentido = "environment") {
  const trilha = { kind: "video", stop: vi.fn(), getSettings: () => ({ facingMode: sentido }) };
  const fluxo = { getTracks: () => [trilha], getVideoTracks: () => [trilha] } as unknown as MediaStream;
  return { trilha, fluxo };
}

function instalarMidia(getUserMedia: (restricoes: MediaStreamConstraints) => Promise<MediaStream>, cameras = 1) {
  const midia = {
    getUserMedia: vi.fn(getUserMedia),
    enumerateDevices: vi.fn(async () => Array.from({ length: cameras }, (_, i) => ({ kind: "videoinput", deviceId: String(i) }))),
  };
  Object.defineProperty(navigator, "mediaDevices", { value: midia, configurable: true });
  return midia;
}

function removerMidia() {
  Object.defineProperty(navigator, "mediaDevices", { value: undefined, configurable: true });
}

beforeEach(() => {
  XhrFalso.instancias = [];
  vi.stubGlobal("XMLHttpRequest", XhrFalso);
  let contador = 0;
  // jsdom não implementa URLs de objeto.
  Object.defineProperty(URL, "createObjectURL", { value: vi.fn(() => `blob:teste/${++contador}`), configurable: true });
  Object.defineProperty(URL, "revokeObjectURL", { value: vi.fn(), configurable: true });
  vi.spyOn(HTMLMediaElement.prototype, "play").mockImplementation(() => Promise.resolve());
  Object.defineProperty(HTMLVideoElement.prototype, "videoWidth", { get: () => 1280, configurable: true });
  Object.defineProperty(HTMLVideoElement.prototype, "videoHeight", { get: () => 720, configurable: true });
  vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockImplementation(() => ({ drawImage: vi.fn() }) as unknown as CanvasRenderingContext2D);
  vi.spyOn(HTMLCanvasElement.prototype, "toBlob").mockImplementation(function (retorno: BlobCallback, tipo?: string) {
    retorno(new Blob([JPEG], { type: tipo ?? "image/png" }));
  });
});

afterEach(() => {
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  removerMidia();
});

// O estado também é anunciado na região aria-live: basta o texto aparecer ao menos uma vez.
async function aparece(texto: string | RegExp) {
  expect((await screen.findAllByText(texto)).length).toBeGreaterThan(0);
}

function lerBytes(blob: Blob): Promise<Uint8Array> {
  return new Promise((resolver) => {
    const leitor = new FileReader();
    leitor.onload = () => resolver(new Uint8Array(leitor.result as ArrayBuffer));
    leitor.readAsArrayBuffer(blob);
  });
}

// O FormData embala o Blob em um novo File: confere nome, tipo e bytes idênticos (sem conversão).
async function mesmoArquivo(enviado: FormDataEntryValue | null, original: Blob) {
  expect(enviado).toBeInstanceOf(Blob);
  const arquivo = enviado as File;
  if (original instanceof File) expect(arquivo.name).toBe(original.name);
  expect(arquivo.type).toBe(original.type);
  expect(await lerBytes(arquivo)).toEqual(await lerBytes(original));
}

function Provedores({ children }: { children: ReactNode }) {
  const cliente = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return <QueryClientProvider client={cliente}><MemoryRouter>{children}</MemoryRouter></QueryClientProvider>;
}

async function abrirCaptura() {
  const usuario = userEvent.setup();
  const montagem = render(<Provedores><CapturaCamera /></Provedores>);
  await usuario.click(screen.getByRole("button", { name: "Capturar foto" }));
  return { usuario, montagem };
}

async function cameraAtiva() {
  const video = await screen.findByLabelText("Imagem da câmera");
  fireEvent.loadedMetadata(video);
  await waitFor(() => expect(screen.getByRole("button", { name: "Fotografar" })).toBeEnabled());
  return video as HTMLVideoElement;
}

describe("disponibilidade e permissão da câmera", () => {
  it("navegador sem getUserMedia: câmera indisponível, sem pedido de permissão, com alternativa nativa", async () => {
    removerMidia();
    await abrirCaptura();
    await aparece("Câmera indisponível neste navegador");
    expect(screen.getByRole("button", { name: "Escolher arquivo" })).toBeInTheDocument();
    const entrada = screen.getByLabelText("Fotografia da câmera do aparelho");
    expect(entrada).toHaveAttribute("capture", "environment");
    expect(entrada).toHaveAttribute("accept", "image/jpeg,image/png");
  });

  it("contexto inseguro (HTTP) não tenta abrir a câmera", async () => {
    const midia = instalarMidia(async () => fluxoFalso().fluxo);
    Object.defineProperty(window, "isSecureContext", { value: false, configurable: true });
    try {
      await abrirCaptura();
      await aparece("Câmera exige conexão HTTPS");
      expect(midia.getUserMedia).not.toHaveBeenCalled();
    } finally {
      Object.defineProperty(window, "isSecureContext", { value: true, configurable: true });
    }
  });

  it("permissão só é pedida após a ação do usuário e o estado pendente é exibido", async () => {
    let conceder: (fluxo: MediaStream) => void = () => undefined;
    const midia = instalarMidia(() => new Promise((resolver) => { conceder = resolver; }));
    render(<Provedores><CapturaCamera /></Provedores>);
    expect(midia.getUserMedia).not.toHaveBeenCalled();
    await userEvent.setup().click(screen.getByRole("button", { name: "Capturar foto" }));
    expect(screen.getAllByText("Aguardando permissão para usar a câmera…").length).toBeGreaterThan(0);
    const restricoes = midia.getUserMedia.mock.calls[0][0] as MediaStreamConstraints;
    expect(restricoes.audio).toBe(false);
    expect((restricoes.video as MediaTrackConstraints).facingMode).toEqual({ ideal: "environment" });
    const { fluxo } = fluxoFalso();
    await act(async () => conceder(fluxo));
    await cameraAtiva();
  });

  it("permissão negada, câmera ocupada e ausente têm mensagens próprias e permitem tentar de novo", async () => {
    const midia = instalarMidia(async () => { throw new DOMException("negado", "NotAllowedError"); });
    const { usuario } = await abrirCaptura();
    await aparece("Permissão de câmera negada");
    midia.getUserMedia.mockImplementationOnce(async () => { throw new DOMException("ocupada", "NotReadableError"); });
    await usuario.click(screen.getByRole("button", { name: "Tentar novamente" }));
    await aparece("Câmera em uso");
    midia.getUserMedia.mockImplementationOnce(async () => { throw new DOMException("nenhuma", "NotFoundError"); });
    await usuario.click(screen.getByRole("button", { name: "Tentar novamente" }));
    await aparece("Nenhuma câmera encontrada");
    expect(classificarErroCamera(new Error("x"))).toBe("falha");
  });

  it("sem câmera traseira: restrição recusada cai para qualquer câmera", async () => {
    const { fluxo } = fluxoFalso("user");
    const midia = instalarMidia(async () => fluxo);
    midia.getUserMedia.mockImplementationOnce(async () => { throw new DOMException("restrição", "OverconstrainedError"); });
    await abrirCaptura();
    await cameraAtiva();
    expect(midia.getUserMedia).toHaveBeenLastCalledWith({ audio: false, video: true });
  });
});

describe("captura, pré-visualização e encerramento", () => {
  it("captura o quadro, registra o instante do quadro (não o do envio) e encerra as trilhas", async () => {
    vi.useFakeTimers({ toFake: ["Date"] });
    const instanteQuadro = new Date("2026-12-02T17:03:21.120Z");
    vi.setSystemTime(instanteQuadro);
    const { trilha, fluxo } = fluxoFalso();
    instalarMidia(async () => fluxo);
    const { usuario } = await abrirCaptura();
    const video = await cameraAtiva();
    expect(video).toHaveAttribute("playsinline");
    expect(video.muted).toBe(true);
    await usuario.click(screen.getByRole("button", { name: "Fotografar" }));
    expect(await screen.findByRole("img", { name: "Pré-visualização da fotografia" })).toHaveAttribute("src", expect.stringMatching(/^blob:/));
    expect(trilha.stop).toHaveBeenCalled();
    expect(screen.queryByLabelText("Imagem da câmera")).not.toBeInTheDocument();
    for (const nome of ["Enviar fotografia", "Fotografar novamente", "Cancelar"]) {
      expect(screen.getByRole("button", { name: nome })).toBeInTheDocument();
    }
    // O envio acontece 10 minutos depois: o horário declarado continua sendo o do quadro.
    vi.setSystemTime(new Date(instanteQuadro.getTime() + 10 * 60_000));
    await usuario.click(screen.getByRole("button", { name: "Enviar fotografia" }));
    await waitFor(() => expect(XhrFalso.instancias).toHaveLength(1));
    const declarado = XhrFalso.instancias[0].cabecalhos["X-Horario-Captura-Declarado"];
    expect(declarado).toMatch(/^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}\.\d{3}[+-]\d{2}:\d{2}$/);
    expect(new Date(declarado).getTime()).toBe(instanteQuadro.getTime());
    expect(declarado).toBe(instanteLocalRfc3339(instanteQuadro));
  });

  it("fotografar novamente reabre a câmera e gera nova chave; cancelar e desmontar encerram trilhas", async () => {
    const fluxos = [fluxoFalso(), fluxoFalso(), fluxoFalso()];
    let indice = 0;
    instalarMidia(async () => fluxos[indice++].fluxo);
    const { usuario, montagem } = await abrirCaptura();
    await cameraAtiva();
    await usuario.click(screen.getByRole("button", { name: "Fotografar" }));
    await screen.findByRole("img", { name: "Pré-visualização da fotografia" });
    await usuario.click(screen.getByRole("button", { name: "Fotografar novamente" }));
    await cameraAtiva();
    expect(fluxos[0].trilha.stop).toHaveBeenCalled();
    await usuario.click(screen.getByRole("button", { name: "Cancelar" }));
    expect(fluxos[1].trilha.stop).toHaveBeenCalled();
    await waitFor(() => expect(screen.queryByRole("dialog")).not.toBeInTheDocument());
    await usuario.click(screen.getByRole("button", { name: "Capturar foto" }));
    await cameraAtiva();
    montagem.unmount();
    expect(fluxos[2].trilha.stop).toHaveBeenCalled();
  });

  it("aba oculta desliga a câmera", async () => {
    const { trilha, fluxo } = fluxoFalso();
    instalarMidia(async () => fluxo);
    await abrirCaptura();
    await cameraAtiva();
    Object.defineProperty(document, "visibilityState", { value: "hidden", configurable: true });
    try {
      act(() => { document.dispatchEvent(new Event("visibilitychange")); });
      expect(trilha.stop).toHaveBeenCalled();
      await aparece("Câmera desligada ao sair da página.");
      expect(screen.getByRole("button", { name: "Ativar câmera" })).toBeInTheDocument();
    } finally {
      Object.defineProperty(document, "visibilityState", { value: "visible", configurable: true });
    }
  });

  it("permissão concedida depois do cancelamento: o fluxo tardio é encerrado", async () => {
    let conceder: (fluxo: MediaStream) => void = () => undefined;
    instalarMidia(() => new Promise((resolver) => { conceder = resolver; }));
    const { usuario } = await abrirCaptura();
    await usuario.click(screen.getByRole("button", { name: "Cancelar" }));
    const { trilha, fluxo } = fluxoFalso();
    await act(async () => conceder(fluxo));
    expect(trilha.stop).toHaveBeenCalled();
  });
});

describe("envio da captura", () => {
  it("mostra progresso, permite nova tentativa com a mesma chave e o mesmo horário e conclui", async () => {
    instalarMidia(async () => fluxoFalso().fluxo);
    const { usuario } = await abrirCaptura();
    await cameraAtiva();
    await usuario.click(screen.getByRole("button", { name: "Fotografar" }));
    await usuario.click(await screen.findByRole("button", { name: "Enviar fotografia" }));
    await waitFor(() => expect(XhrFalso.instancias).toHaveLength(1));
    const primeira = XhrFalso.instancias[0];
    expect((primeira.metodo + " " + primeira.url)).toBe("POST /api/fotografias");
    const arquivo = primeira.corpo!.get("arquivo") as File;
    expect(arquivo).toBeInstanceOf(Blob);
    expect(arquivo.type).toBe("image/jpeg");
    expect(arquivo.name).toMatch(/^captura-\d{8}-\d{6}\.jpg$/);
    act(() => primeira.progredir(50, 100));
    expect(screen.getByRole("progressbar", { name: "Progresso do envio" })).toHaveAttribute("aria-valuenow", "50");
    expect(screen.getByRole("button", { name: "Fechar" })).toBeDisabled();
    act(() => primeira.falharRede());
    await aparece("Envio não concluído");
    await usuario.click(screen.getByRole("button", { name: "Tentar novamente" }));
    await waitFor(() => expect(XhrFalso.instancias).toHaveLength(2));
    const segunda = XhrFalso.instancias[1];
    expect(segunda.cabecalhos["Idempotency-Key"]).toBe(primeira.cabecalhos["Idempotency-Key"]);
    expect(segunda.cabecalhos["Idempotency-Key"]).toMatch(/^[0-9a-f]{32}$/);
    expect(segunda.cabecalhos["X-Horario-Captura-Declarado"]).toBe(primeira.cabecalhos["X-Horario-Captura-Declarado"]);
    await mesmoArquivo(segunda.corpo!.get("arquivo"), arquivo);
    act(() => segunda.progredir(100, 100));
    await act(async () => segunda.responder(200, fotoPublica()));
    await aparece("Fotografia já registrada");
    expect(screen.getByRole("link", { name: "Acompanhar análise" })).toHaveAttribute("href", `/fotografias/${FOTO_ID}`);
  });

  it("recusa definitiva (relógio implausível) não oferece reenvio da mesma captura", async () => {
    instalarMidia(async () => fluxoFalso().fluxo);
    const { usuario } = await abrirCaptura();
    await cameraAtiva();
    await usuario.click(screen.getByRole("button", { name: "Fotografar" }));
    await usuario.click(await screen.findByRole("button", { name: "Enviar fotografia" }));
    await waitFor(() => expect(XhrFalso.instancias).toHaveLength(1));
    await act(async () => XhrFalso.instancias[0].responder(422, { detail: { codigo: "horario_declarado_implausivel", mensagem: "x" } }));
    await aparece(/relógio deste aparelho diverge do servidor/);
    expect(screen.queryByRole("button", { name: "Tentar novamente" })).not.toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Fotografar novamente" })).toBeInTheDocument();
  });

  it("alternativa nativa (input capture) envia os bytes do arquivo sem horário declarado", async () => {
    removerMidia();
    const usuario = userEvent.setup({ applyAccept: false });
    render(<Provedores><CapturaCamera /></Provedores>);
    await usuario.click(screen.getByRole("button", { name: "Capturar foto" }));
    const arquivo = new File([JPEG], "IMG_0001.jpg", { type: "image/jpeg" });
    await usuario.upload(screen.getByLabelText("Fotografia da câmera do aparelho"), arquivo);
    await usuario.click(await screen.findByRole("button", { name: "Enviar fotografia" }));
    await waitFor(() => expect(XhrFalso.instancias).toHaveLength(1));
    expect(XhrFalso.instancias[0].cabecalhos).not.toHaveProperty("X-Horario-Captura-Declarado");
    await mesmoArquivo(XhrFalso.instancias[0].corpo!.get("arquivo"), arquivo);
  });
});

describe("seleção de arquivos da galeria", () => {
  it("valida formato pelos bytes, HEIC, vazio e 8 MiB; envia os arquivos originais com progresso", async () => {
    const usuario = userEvent.setup({ applyAccept: false });
    render(<Provedores><EnvioFotografias /></Provedores>);
    const arquivos = [
      new File([JPEG], "a.jpg", { type: "image/jpeg" }),
      new File([PNG], "b.png", { type: "image/png" }),
      new File([HEIC], "c.heic", { type: "image/heic" }),
      new File([HEIC], "d.jpg", { type: "image/jpeg" }),               // HEIC renomeado
      new File([PNG], "e.jpg", { type: "image/jpeg" }),                // conteúdo PNG com nome JPEG
      new File([new Uint8Array(8 * 1024 * 1024 + 1)], "f.jpg", { type: "image/jpeg" }),
      new File([], "g.png", { type: "image/png" }),
    ];
    await usuario.upload(screen.getByLabelText("Arquivos de fotografia"), arquivos);
    const dialogo = await screen.findByRole("dialog");
    expect(within(dialogo).getAllByText(MENSAGEM_HEIF)).toHaveLength(2);
    expect(within(dialogo).getByText(/não corresponde ao tipo ou à extensão/)).toBeInTheDocument();
    expect(within(dialogo).getByText(/acima do limite de 8 MiB/)).toBeInTheDocument();
    expect(within(dialogo).getByText("Arquivo vazio.")).toBeInTheDocument();
    expect(within(dialogo).getAllByText("Na fila")).toHaveLength(2);
    await usuario.click(within(dialogo).getByRole("button", { name: "Enviar" }));
    await waitFor(() => expect(XhrFalso.instancias).toHaveLength(1));
    const primeira = XhrFalso.instancias[0];
    await mesmoArquivo(primeira.corpo!.get("arquivo"), arquivos[0]);
    expect(primeira.cabecalhos).not.toHaveProperty("X-Horario-Captura-Declarado");
    act(() => primeira.progredir(30, 100));
    expect(within(dialogo).getByRole("progressbar", { name: "Progresso de a.jpg" })).toHaveAttribute("aria-valuenow", "30");
    await act(async () => primeira.responder(201, fotoPublica({ fonte_horario: "ausente", captura_declarada_utc: null, offset_captura_declarada: null })));
    await waitFor(() => expect(XhrFalso.instancias).toHaveLength(2));
    act(() => XhrFalso.instancias[1].falharRede());
    expect(await within(dialogo).findByText("Falhou")).toBeInTheDocument();
    const chaveOriginal = XhrFalso.instancias[1].cabecalhos["Idempotency-Key"];
    expect(chaveOriginal).not.toBe(primeira.cabecalhos["Idempotency-Key"]);
    await usuario.click(within(dialogo).getByRole("button", { name: "Enviar" }));
    await waitFor(() => expect(XhrFalso.instancias).toHaveLength(3));
    expect(XhrFalso.instancias[2].cabecalhos["Idempotency-Key"]).toBe(chaveOriginal);
    await mesmoArquivo(XhrFalso.instancias[2].corpo!.get("arquivo"), arquivos[1]);
  });

  it("detecção de assinatura e validação síncrona", async () => {
    expect(detectarFormato(JPEG)).toBe("jpeg");
    expect(detectarFormato(PNG)).toBe("png");
    expect(detectarFormato(HEIC)).toBe("heif");
    expect(detectarFormato(new Uint8Array([0x47, 0x49, 0x46, 0x38]))).toBe("desconhecido");
    expect(validarArquivo(new File([HEIC], "x.HEIC", { type: "" }))).toBe(MENSAGEM_HEIF);
    expect(validarArquivo(new File([JPEG], "x.jpg", { type: "" }))).toBeNull();
    expect(await verificarArquivo(new File([JPEG], "sem-extensao", { type: "" }))).toBeNull();
    expect(await verificarArquivo(new File([new Uint8Array([0x47, 0x49, 0x46])], "x", { type: "" }))).toMatch(/Formato não aceito/);
  });
});

describe("horários exibidos", () => {
  it("instante declarado é exibido no fuso declarado", () => {
    expect(formatarInstanteNoDeslocamento("2026-12-02T17:03:21.120Z", "-03:00")).toBe("02/12/2026 14:03:21 (UTC-03:00)");
    expect(formatarInstanteNoDeslocamento("2026-12-02T23:30:00Z", "+05:45")).toBe("03/12/2026 05:15:00 (UTC+05:45)");
  });
});

// ---------- Galeria compartilhada entre aparelhos ----------
function json(corpo: unknown, estado = 200) {
  return new Response(JSON.stringify(corpo), { status: estado, headers: { "Content-Type": "application/json" } });
}

const ADMIN = { identificador: "11111111-1111-1111-1111-111111111111", nome_usuario: "admin", papel: "administrador", ativo: true, criado_em: "2026-11-01T00:00:00Z", atualizado_em: "2026-11-01T00:00:00Z" };
const CLIENTE = { ...ADMIN, identificador: "22222222-2222-2222-2222-222222222222", nome_usuario: "pessoa", papel: "cliente" };

function itemGaleria(fotoId: string, estadoAnalise = "pendente") {
  return { ...fotoPublica({ foto_id: fotoId, estado_analise: estadoAnalise }), sha256: undefined, versao_objeto: undefined,
           quantidade_deteccoes: estadoAnalise === "concluido" ? 2 : null, texto_ocr_encontrado: estadoAnalise === "concluido" ? false : null,
           versoes_disponiveis: [] };
}

function montarGaleria(perfil: typeof ADMIN, paginas: () => unknown) {
  const chamadas: string[] = [];
  vi.stubGlobal("fetch", vi.fn(async (entrada: string, init: RequestInit = {}) => {
    const url = new URL(entrada, "http://localhost");
    chamadas.push(url.pathname);
    if (url.pathname === "/autenticacao/entrar" && init.method === "POST") return json({ access_token: "tok", token_type: "bearer", expires_in: 900 });
    if (url.pathname === "/usuarios/eu") return json(perfil);
    if (url.pathname === "/api/fotografias") return json(paginas());
    return json({ detail: "não simulado" }, 404);
  }));
  const cliente = new QueryClient({ defaultOptions: { queries: { retry: false, refetchOnWindowFocus: false } } });
  render(
    <QueryClientProvider client={cliente}>
      <MemoryRouter initialEntries={["/fotografias"]}><ProvedorSessao><App /></ProvedorSessao></MemoryRouter>
    </QueryClientProvider>,
  );
  return chamadas;
}

async function entrar() {
  const usuario = userEvent.setup(vi.isFakeTimers() ? { advanceTimers: vi.advanceTimersByTime } : {});
  await usuario.type(await screen.findByLabelText("Usuário"), "admin");
  await usuario.type(screen.getByLabelText("Senha"), "correta");
  await usuario.click(screen.getByRole("button", { name: "Entrar" }));
}

const pagina = (itens: unknown[]) => ({ itens, proximo_cursor: null, limite: 24, ordenacao: "enviada_em", versao_pipeline: "yolov8s-coco-tesseract-v3-ocr-det" });

describe("galeria atualizada entre aparelhos", () => {
  it("administrador vê Capturar foto e Selecionar arquivos; cliente não", async () => {
    montarGaleria(CLIENTE, () => pagina([]));
    await entrar();
    expect(await screen.findByText("Nenhuma fotografia encontrada")).toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Capturar foto/ })).not.toBeInTheDocument();
    expect(screen.queryByRole("button", { name: /Selecionar arquivos/ })).not.toBeInTheDocument();
  });

  it("polling periódico mostra fotografia nova e estado de análise atualizado sem recarregar", { timeout: 30000 }, async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    let itens = [itemGaleria("55555555-5555-5555-5555-555555555555")];
    const chamadas = montarGaleria(ADMIN, () => pagina(itens));
    await entrar();
    expect(await screen.findByRole("button", { name: /Capturar foto/ })).toBeInTheDocument();
    expect(screen.getByRole("button", { name: /Selecionar arquivos/ })).toBeInTheDocument();
    await waitFor(() => expect(within(screen.getByRole("main")).getAllByRole("listitem")).toHaveLength(1));
    expect(within(screen.getByRole("main")).getByRole("listitem")).toHaveTextContent("Aguardando processamento");
    const antes = chamadas.filter((caminho) => caminho === "/api/fotografias").length;
    // Outro aparelho envia uma foto e o worker conclui a primeira.
    itens = [itemGaleria(FOTO_ID), itemGaleria("55555555-5555-5555-5555-555555555555", "concluido")];
    await act(async () => { await vi.advanceTimersByTimeAsync(INTERVALO_GALERIA_MS + 100); });
    await waitFor(() => expect(within(screen.getByRole("main")).getAllByRole("listitem")).toHaveLength(2));
    expect(chamadas.filter((caminho) => caminho === "/api/fotografias").length).toBeGreaterThan(antes);
    const cartoes = within(screen.getByRole("main")).getAllByRole("listitem");
    expect(screen.queryByText(/Estado da análise na versão/)).not.toBeInTheDocument();
    expect(cartoes[1]).toHaveTextContent("Concluída");
    expect(cartoes[1]).toHaveTextContent("2 detecções");
    expect(cartoes[0]).toHaveTextContent("Aguardando processamento");
    expect(within(screen.getByRole("main")).queryByText(/· navegador/)).not.toBeInTheDocument();
    expect(within(screen.getByRole("main")).getAllByTitle("Horário informado pelo relógio do aparelho no momento da captura")).toHaveLength(2);
  });

  it("exibe o resultado histórico com zero detecções e diferencia a foto sem tarefa", async () => {
    const historica = { ...itemGaleria(FOTO_ID, "concluido"), versoes_disponiveis: ["modelo-antigo"], quantidade_deteccoes: 0 };
    const semTarefa = itemGaleria("55555555-5555-5555-5555-555555555555", "nao_analisada");
    montarGaleria(ADMIN, () => pagina([historica, semTarefa]));
    await entrar();
    expect(await screen.findByText("0 detecções")).toBeInTheDocument();
    expect(screen.getByText("Concluída", { selector: "span" })).toBeInTheDocument();
    expect(within(screen.getAllByRole("listitem")[1]).getByText("Não analisada")).toBeInTheDocument();
    expect(screen.queryByText("Aguardando processamento", { selector: "span" })).not.toBeInTheDocument();
    expect(screen.queryByText("modelo-antigo")).not.toBeInTheDocument();
  });

  it("retornar à aba consulta a galeria novamente", async () => {
    let itens: unknown[] = [];
    const chamadas = montarGaleria(ADMIN, () => pagina(itens));
    await entrar();
    expect(await screen.findByText("Nenhuma fotografia encontrada")).toBeInTheDocument();
    itens = [itemGaleria(FOTO_ID)];
    const antes = chamadas.filter((caminho) => caminho === "/api/fotografias").length;
    act(() => { focusManager.setFocused(false); });
    act(() => { focusManager.setFocused(true); });
    await waitFor(() => expect(chamadas.filter((caminho) => caminho === "/api/fotografias").length).toBeGreaterThan(antes));
    expect(await screen.findByText(/02\/12\/2026 14:03:21 \(UTC-03:00\)/)).toBeInTheDocument();
    act(() => { focusManager.setFocused(undefined); });
  });
});
