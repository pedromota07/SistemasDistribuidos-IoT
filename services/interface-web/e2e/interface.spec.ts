import { expect, test, type BrowserContext, type Page } from "@playwright/test";
import { randomUUID } from "node:crypto";
import { existsSync, readFileSync, writeFileSync } from "node:fs";
import path from "node:path";

// Fluxos reais contra a API de prova (banco isolado). Fase 1: antes do worker; fase 2: após o worker.
const ADMIN = { usuario: process.env.E2E_ADMIN_USUARIO ?? "", senha: process.env.E2E_ADMIN_SENHA ?? "" };
const CLIENTE = { usuario: process.env.E2E_CLIENTE_USUARIO ?? "", senha: process.env.E2E_CLIENTE_SENHA ?? "" };
const AMOSTRAS = process.env.DIRETORIO_AMOSTRAS ?? "";
const ESTADO = process.env.ARQUIVO_ESTADO_E2E ?? "estado-e2e.json";

interface EstadoE2E { fotos: Record<string, string> }

function lerEstado(): EstadoE2E {
  return existsSync(ESTADO) ? JSON.parse(readFileSync(ESTADO, "utf-8")) : { fotos: {} };
}

async function entrar(page: Page, credencial: { usuario: string; senha: string }, destino = "/") {
  await page.goto(destino);
  await page.getByLabel("Usuário").fill(credencial.usuario);
  await page.getByLabel("Senha").fill(credencial.senha);
  await page.getByRole("button", { name: "Entrar" }).click();
  await expect(page.getByRole("button", { name: /Sair/ })).toBeVisible();
}

/** Navegação dentro da SPA (sem recarregar a página, que descartaria o token em memória). */
async function irPara(page: Page, caminho: string) {
  await page.evaluate((destino) => {
    window.history.pushState({}, "", destino);
    window.dispatchEvent(new PopStateEvent("popstate"));
  }, caminho);
}

test.describe("@fase1 antes da análise", () => {
  test.describe.configure({ mode: "serial" });

  test("login inválido, cabeçalhos de segurança e rotas fora da interface", async ({ page, request }) => {
    const resposta = await page.goto("/");
    const cabecalhos = resposta!.headers();
    expect(cabecalhos["content-security-policy"]).toContain("default-src 'self'");
    expect(cabecalhos["x-frame-options"]).toBe("DENY");
    await page.getByLabel("Usuário").fill(ADMIN.usuario);
    await page.getByLabel("Senha").fill("senha-incorreta");
    await page.getByRole("button", { name: "Entrar" }).click();
    await expect(page.getByText(/Usuário ou senha inválidos/)).toBeVisible();
    expect((await request.get("/docs")).status()).toBe(404);
    expect((await request.get("/openapi.json")).status()).toBe(404);
    expect((await request.get("/api/fotografias")).status()).toBe(401);
  });

  test("administrador: visão geral real, cadastro de conta e envio com progresso", async ({ page }) => {
    await entrar(page, ADMIN);
    await expect(page.getByRole("heading", { name: "Visão geral" })).toBeVisible();
    await expect(page.getByText("Nenhuma tarefa registrada")).toBeVisible();
    expect(await page.evaluate(() => localStorage.length + sessionStorage.length)).toBe(0);

    await page.getByRole("link", { name: /Usuários/ }).click();
    await page.getByRole("button", { name: /Nova conta/ }).click();
    const dialogo = page.getByRole("dialog");
    await dialogo.getByLabel("Usuário").fill("conta_e2e");
    await dialogo.getByLabel("Senha", { exact: true }).fill("curta");
    await dialogo.getByLabel("Confirmar senha").fill("curta");
    await dialogo.getByRole("button", { name: "Criar conta" }).click();
    await expect(dialogo.getByText("A senha precisa ter ao menos 12 caracteres.")).toBeVisible();
    const senhaTeste = randomUUID();
    await dialogo.getByLabel("Senha", { exact: true }).fill(senhaTeste);
    await dialogo.getByLabel("Confirmar senha").fill(senhaTeste);
    await dialogo.getByRole("button", { name: "Criar conta" }).click();
    await expect(page.getByRole("cell", { name: "conta_e2e" })).toBeVisible();
    await expect(page.getByRole("row", { name: /admin_interface/ }).getByText("Sua conta")).toBeVisible();

    await page.getByRole("link", { name: /Fotografias/ }).click();
    await expect(page.getByText("Nenhuma fotografia encontrada")).toBeVisible();
    await page.getByRole("button", { name: /Enviar fotografias/ }).click();
    const envio = page.getByRole("dialog");
    await envio.getByLabel("Selecionar arquivos").setInputFiles([
      path.join(AMOSTRAS, "casa.jpg"), path.join(AMOSTRAS, "casa_orientacao6_exif_fuso.jpg"), path.join(AMOSTRAS, "invalido.gif"),
    ]);
    await expect(envio.getByText("Formato não aceito. Envie JPEG ou PNG.")).toBeVisible();
    await envio.getByRole("button", { name: "Enviar", exact: true }).click();
    await expect(envio.getByText("Enviada")).toHaveCount(2, { timeout: 60_000 });
    const links = envio.getByRole("link", { name: "Acompanhar análise" });
    await expect(links).toHaveCount(2);
    const ids = await links.evaluateAll((itens) => itens.map((item) => (item as HTMLAnchorElement).pathname.split("/").pop()!));
    writeFileSync(ESTADO, JSON.stringify({ fotos: { casa: ids[0], rotacionada: ids[1] } }));
    await page.keyboard.press("Escape");
    await expect(page.locator("main ul > li")).toHaveCount(2);
    await expect(page.locator("main ul > li").getByText("Aguardando processamento")).toHaveCount(2);
  });

  test("cliente: consulta sem envio nem administração; API recusa envio", async ({ page }) => {
    await entrar(page, CLIENTE, "/contas");
    await expect(page.getByText("Acesso restrito")).toBeVisible();
    await expect(page.getByRole("link", { name: /Usuários/ })).toHaveCount(0);
    await page.getByRole("link", { name: /Fotografias/ }).click();
    await expect(page.locator("main ul > li")).toHaveCount(2);
    await expect(page.getByRole("button", { name: /Enviar fotografias/ })).toHaveCount(0);
    await page.getByRole("link", { name: /Sensores/ }).click();
    await expect(page.getByText("Origem dos sensores não configurada.")).toBeVisible();
  });

  test("cliente recebe 403 ao enviar diretamente à API", async ({ request }) => {
    const login = await request.post("/autenticacao/entrar", { data: { nome_usuario: CLIENTE.usuario, senha: CLIENTE.senha } });
    const { access_token: token } = await login.json();
    const resposta = await request.post("/api/fotografias", {
      headers: { Authorization: `Bearer ${token}` },
      multipart: { arquivo: { name: "x.jpg", mimeType: "image/jpeg", buffer: readFileSync(path.join(AMOSTRAS, "casa.jpg")) } },
    });
    expect(resposta.status()).toBe(403);
    const { fotos } = lerEstado();
    expect((await request.get(`/api/fotografias/${fotos.casa}/arquivo`)).status()).toBe(401);
    const comToken = await request.get(`/api/fotografias/${fotos.casa}/arquivo`, { headers: { Authorization: `Bearer ${token}` } });
    expect(comToken.status()).toBe(200);
    expect(comToken.headers()["content-type"]).toBe("image/jpeg");
  });

  test("recarregar rota interna exige novo login e retorna ao destino", async ({ page }) => {
    const { fotos } = lerEstado();
    await entrar(page, CLIENTE, `/fotografias/${fotos.casa}`);
    await expect(page.getByRole("heading", { name: `Fotografia ${fotos.casa.slice(0, 8)}` })).toBeVisible();
    await page.reload();
    await expect(page.getByRole("button", { name: "Entrar" })).toBeVisible();
    await page.getByLabel("Usuário").fill(CLIENTE.usuario);
    await page.getByLabel("Senha").fill(CLIENTE.senha);
    await page.getByRole("button", { name: "Entrar" }).click();
    await expect(page.getByRole("heading", { name: `Fotografia ${fotos.casa.slice(0, 8)}` })).toBeVisible();
  });
});

test.describe("@fase2 após a análise", () => {
  // Uma sessão por perfil e navegação dentro da aplicação: atrás do Nginx o limite de login da API
  // (10/min por IP) é compartilhado, então cada teste não faz login próprio.
  test.describe.configure({ mode: "serial" });
  let admin: Page;
  let cliente: Page;
  let contextos: BrowserContext[] = [];

  test.beforeAll(async ({ browser }) => {
    const opcoes = { baseURL: process.env.URL_INTERFACE ?? "http://127.0.0.1:8090", locale: "pt-BR", timezoneId: "America/Sao_Paulo" };
    contextos = [await browser.newContext(opcoes), await browser.newContext(opcoes)];
    admin = await contextos[0].newPage();
    cliente = await contextos[1].newPage();
    await entrar(admin, ADMIN);
    await entrar(cliente, CLIENTE);
  });

  test.afterAll(async () => {
    await Promise.all(contextos.map((contexto) => contexto.close()));
  });

  test("detalhe: análise concluída, caixas sobre a imagem e OCR", async () => {
    const { fotos } = lerEstado();
    const page = cliente;
    await irPara(page, `/fotografias/${fotos.casa}`);
    await expect(page.locator("section").filter({ hasText: "Análise" }).getByText("Concluída").first()).toBeVisible();
    const titulo = page.getByRole("heading", { name: /Detecções \(\d+\)/ });
    await expect(titulo).toBeVisible();
    const quantidade = Number((await titulo.textContent())!.match(/\((\d+)\)/)![1]);
    await expect(page.locator("figure svg rect")).toHaveCount(quantidade);
    const canvas = page.locator("figure canvas");
    await expect(canvas).toBeVisible();
    // Cada caixa precisa ficar dentro da área desenhada.
    const caixas = await page.locator("figure svg rect").evaluateAll((retangulos) => retangulos.map((r) => (r as SVGGraphicsElement).getBoundingClientRect()));
    const area = await canvas.boundingBox();
    for (const caixa of caixas) {
      expect(caixa.left).toBeGreaterThanOrEqual(area!.x - 1);
      expect(caixa.right).toBeLessThanOrEqual(area!.x + area!.width + 1);
    }
    await expect(page.getByText("Orientação EXIF")).toBeVisible();
  });

  test("orientação EXIF 6: imagem e caixas giradas juntas; horário de captura com fuso", async () => {
    const { fotos } = lerEstado();
    const page = admin;
    await irPara(page, `/fotografias/${fotos.rotacionada}`);
    await expect(page.getByText("Orientação EXIF 6 aplicada à imagem e às caixas.")).toBeVisible();
    const dimensoes = await page.locator("figure canvas").evaluate((c) => [(c as HTMLCanvasElement).width, (c as HTMLCanvasElement).height]);
    const viewBox = await page.locator("figure svg").getAttribute("viewBox");
    expect(viewBox).toBe(`0 0 ${dimensoes[0]} ${dimensoes[1]}`);
    const imagem = await page.locator("figure canvas").boundingBox();
    const sobreposicao = await page.locator("figure svg").boundingBox();
    expect(imagem).not.toBeNull();
    expect(sobreposicao).toEqual(imagem);
    const metadados = page.locator("section").filter({ hasText: "Metadados" });
    await expect(metadados.getByText("EXIF com fuso")).toBeVisible();
    await expect(metadados.getByText("20/11/2026 09:00:00 (UTC-03:00)").first()).toBeVisible();
    const dimensoesArquivo = await metadados.getByText(/× .* px/).textContent();
    const [largura, altura] = dimensoesArquivo!.match(/(\d+) × (\d+)/)!.slice(1).map(Number);
    expect(dimensoes).toEqual([altura, largura]);
  });

  test("histórico integrado: foto com captura confiável, sem correlação inventada", async () => {
    const { fotos } = lerEstado();
    const page = admin;
    await irPara(page, "/historico?inicio=2026-11-20T06:00&fim=2026-11-20T12:00");
    await expect(page.getByText("Origem dos sensores não configurada")).toBeVisible();
    await expect(page.getByRole("link", { name: fotos.rotacionada.slice(0, 8) })).toBeVisible();
  });

  test("galeria por captura e visão geral refletem o banco", async () => {
    const page = admin;
    await irPara(page, "/fotografias?ordenar=capturada_em_utc");
    await expect(page.locator("main ul > li")).toHaveCount(1);
    await page.getByRole("link", { name: /Visão geral/ }).click();
    await expect(page.getByRole("cell", { name: /Concluída/ }).first()).toBeVisible();
  });

  test("estado operacional sanitizado; worker não é declarado saudável", async () => {
    const page = admin;
    await irPara(page, "/sistema");
    const lista = page.locator("main li");
    await expect(lista.filter({ hasText: "Banco de metadados" }).getByText("Disponível")).toBeVisible();
    await expect(lista.filter({ hasText: "Armazenamento de fotografias" }).getByText("Disponível")).toBeVisible();
    await expect(lista.filter({ hasText: "Origem dos sensores" }).getByText("Não configurado")).toBeVisible();
    await expect(lista.filter({ hasText: "Worker de análise" }).getByText("Desconhecido")).toBeVisible();
    expect(await page.content()).not.toMatch(/secret|password|metadata-db|seaweedfs:8333/i);
  });

  test("gráfico de sensores renderiza resposta no formato do contrato (rota interceptada só neste teste)", async () => {
    const page = cliente;
    await irPara(page, "/");
    await page.route("**/api/sensores/leituras?**", async (rota) => {
      const url = new URL(rota.request().url());
      const inicio = new Date(url.searchParams.get("inicio")!).getTime();
      const leituras = Array.from({ length: 12 }, (_, i) => ({
        instante: new Date(inicio + (i + 1) * 3600_000).toISOString(), campo: "temperature", valor: 20 + i / 2, marcadores: { sensor_id: "teste" },
      }));
      await rota.fulfill({ json: {
        inicio: new Date(inicio).toISOString(), fim: new Date(inicio + 86400_000).toISOString(), leituras, quantidade: 12, limite: 1000,
        campos_consultados: ["temperature", "humidity"], campos_ausentes: ["humidity"], unidades: { temperature: null, humidity: null },
        unidades_confirmadas: false, origem: "simulada", identificador_requisicao: "e2e" } });
    });
    await page.getByRole("link", { name: /Sensores/ }).click();
    await expect(page.getByRole("img", { name: "Gráfico de Temperatura" }).locator("canvas")).toBeVisible();
    await expect(page.getByText("Campo ausente no período")).toBeVisible();
    await expect(page.getByText("Unidades não confirmadas pela origem")).toBeVisible();
  });

  test("layout móvel: menu recolhível e sem rolagem horizontal", async () => {
    const page = cliente;
    await page.setViewportSize({ width: 390, height: 844 });
    await irPara(page, "/fotografias");
    await expect(page.getByRole("button", { name: "Abrir menu" })).toBeVisible();
    const largura = await page.evaluate(() => [document.documentElement.scrollWidth, window.innerWidth]);
    expect(largura[0]).toBeLessThanOrEqual(largura[1]);
    await page.getByRole("button", { name: "Abrir menu" }).click();
    await page.getByRole("link", { name: /Histórico integrado/ }).click();
    await expect(page.getByRole("heading", { name: "Histórico integrado" })).toBeVisible();
  });
});
