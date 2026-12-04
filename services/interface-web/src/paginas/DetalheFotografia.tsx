import { ArrowLeft, Download } from "lucide-react";
import { useMemo, useRef, useState, type ReactNode } from "react";
import { Link, useParams, useSearchParams } from "react-router-dom";
import { LIMITE_ACOMPANHAMENTO_MS, useAnalise, useFotografia } from "../api/consultas";
import type { Analise, Fotografia } from "../api/tipos";
import {
  Aviso, Botao, Cabecalho, Carregando, FalhaConsulta, ListaDefinicao, Secao, Selecao, Selo, Vazio,
} from "../componentes/base";
import { useArquivoFotografia, useUrlObjeto } from "../componentes/ImagemProtegida";
import { AssociacaoAmbiental } from "../componentes/AssociacaoAmbiental";
import { VisualizadorAnalise, corDeteccao } from "../componentes/VisualizadorAnalise";
import { formatarBytes, formatarHorarioCivil, formatarInstante, formatarInstanteNoDeslocamento, paraCampoLocal } from "../util/datas";
import {
  ESTADO_ANALISE, ESTADO_ARMAZENAMENTO, ESTADO_OCR, FONTE_HORARIO, MOTIVO_OCR, descreverCodigo, rotuloVersao,
} from "../util/rotulos";

function MetadadosFotografia({ foto, orientacao }: { foto: Fotografia; orientacao: number | undefined }) {
  return (
    <ListaDefinicao itens={[
      ["Identificador", <span className="font-mono text-xs">{foto.foto_id}</span>],
      ...(foto.fonte_horario === "navegador_declarado" ? [
        ["Captura (declarada pelo navegador)", <span title="Relógio do aparelho no instante do quadro; sem a proveniência de um EXIF">
          {formatarInstanteNoDeslocamento(foto.captura_declarada_utc, foto.offset_captura_declarada)}</span>],
        ["Captura (UTC)", formatarInstante(foto.captura_declarada_utc)],
      ] as [string, ReactNode][] : [
        ["Captura (UTC convertido)", foto.capturada_em_utc ? formatarInstante(foto.capturada_em_utc) : "—"],
        ["Captura (EXIF original)", formatarHorarioCivil(foto.capturada_em_local, foto.offset_captura)],
      ] as [string, ReactNode][]),
      ["Fonte do horário", <Selo rotulo={FONTE_HORARIO[foto.fonte_horario]} />],
      ["Envio (servidor)", formatarInstante(foto.enviada_em)],
      ["Armazenamento", <Selo rotulo={ESTADO_ARMAZENAMENTO[foto.estado_armazenamento]} />],
      ["Formato", `${foto.mime} · ${foto.largura} × ${foto.altura} px · ${formatarBytes(foto.tamanho_bytes)}`],
      ["Orientação EXIF", orientacao === undefined ? "—" : orientacao === 1 ? "1 (normal)" : String(orientacao)],
    ]} />
  );
}

function ResumoTarefa({ analise }: { analise: Analise }) {
  const tarefa = analise.tarefa;
  if (!tarefa) {
    return (
      <Aviso tom="neutro" titulo="Sem tarefa nesta versão">
        A fotografia não foi enfileirada para a versão {rotuloVersao(analise.versao_pipeline)}. A consulta não dispara processamento.
      </Aviso>
    );
  }
  return (
    <ListaDefinicao itens={[
      ["Estado", <Selo rotulo={ESTADO_ANALISE[tarefa.estado]} />],
      ["Tentativas", `${tarefa.tentativas} de ${tarefa.maximo_tentativas}`],
      ["Criada", formatarInstante(tarefa.criado_em)],
      ["Iniciada", formatarInstante(tarefa.iniciado_em)],
      ["Concluída", formatarInstante(tarefa.concluido_em)],
      ...(tarefa.proxima_execucao ? [["Próxima tentativa", formatarInstante(tarefa.proxima_execucao)] as [string, string]] : []),
      ...(tarefa.erro_codigo ? [["Erro", <span><span className="font-mono text-xs">{tarefa.erro_codigo}</span> {descreverCodigo(tarefa.erro_codigo) !== tarefa.erro_codigo ? `— ${descreverCodigo(tarefa.erro_codigo)}` : ""}</span>] as [string, ReactNode]] : []),
      ...(tarefa.reserva_expirada ? [["Reserva", <Selo rotulo={{ texto: "Reserva expirada", tom: "atencao" }} />] as [string, ReactNode]] : []),
    ]} />
  );
}

export function DetalheFotografia() {
  const { fotoId = "" } = useParams();
  const [busca, definirBusca] = useSearchParams();
  const versao = busca.get("versao");
  const inicioAcompanhamento = useRef(Date.now());
  const [selecionada, definirSelecionada] = useState<number | null>(null);
  const foto = useFotografia(fotoId);
  const analise = useAnalise(fotoId, versao, inicioAcompanhamento.current);
  const armazenada = foto.data?.estado_armazenamento === "armazenado";
  const arquivo = useArquivoFotografia(fotoId, armazenada);
  const urlDownload = useUrlObjeto(arquivo.data?.blob);
  const resultado = analise.data?.resultado ?? null;
  const deteccoes = useMemo(() => resultado?.deteccoes ?? [], [resultado]);

  if (foto.isPending) return <Carregando />;
  if (foto.isError) return <FalhaConsulta erro={foto.error} />;
  const dadosFoto = foto.data;
  const versoes = analise.data?.versoes_disponiveis ?? [];
  const versaoAtual = analise.data?.versao_pipeline ?? versao;
  const acompanhando = analise.data && !["concluido", "erro"].includes(analise.data.estado_analise) && analise.data.tarefa;
  const tempoEsgotado = Date.now() - inicioAcompanhamento.current > LIMITE_ACOMPANHAMENTO_MS;
  // EXIF com fuso, ou o horário declarado pelo navegador (identificado como tal no histórico).
  const capturaReferencia = dadosFoto.capturada_em_utc
    ?? (dadosFoto.fonte_horario === "navegador_declarado" ? dadosFoto.captura_declarada_utc : null);
  const linkHistorico = capturaReferencia ? (() => {
    const centro = new Date(capturaReferencia);
    return `/historico?inicio=${encodeURIComponent(paraCampoLocal(new Date(centro.getTime() - 3 * 3600_000)))}&fim=${encodeURIComponent(paraCampoLocal(new Date(centro.getTime() + 3 * 3600_000)))}`;
  })() : null;

  return (
    <>
      <Link to="/fotografias" className="mb-2 inline-flex items-center gap-1 text-sm text-slate-600 hover:text-slate-900">
        <ArrowLeft aria-hidden className="h-4 w-4" /> Fotografias
      </Link>
      <Cabecalho titulo={`Fotografia ${dadosFoto.foto_id.slice(0, 8)}`}
        acoes={(
          <>
            {versoes.length > 0 && (
              <label className="flex items-center gap-2 text-sm">
                <span className="text-slate-600">Versão do pipeline</span>
                <Selecao value={versaoAtual ?? ""} onChange={(e) => { const nova = new URLSearchParams(busca); nova.set("versao", e.target.value); definirBusca(nova, { replace: true }); definirSelecionada(null); }}>
                  {!versoes.includes(versaoAtual ?? "") && versaoAtual && <option value={versaoAtual}>{rotuloVersao(versaoAtual)} (sem tarefa)</option>}
                  {versoes.map((item) => <option key={item} value={item}>{rotuloVersao(item)}</option>)}
                </Selecao>
              </label>
            )}
            {urlDownload && (
              <a href={urlDownload} download={`${dadosFoto.foto_id}.${dadosFoto.mime === "image/png" ? "png" : "jpg"}`}>
                <Botao type="button" tabIndex={-1}><Download aria-hidden className="h-4 w-4" /> Original</Botao>
              </a>
            )}
          </>
        )} />

      <div className="grid gap-4 xl:grid-cols-[minmax(0,1fr)_24rem]">
        <Secao titulo="Imagem e detecções">
          {!armazenada ? (
            <Vazio titulo="Fotografia ainda não armazenada" />
          ) : arquivo.isPending ? (
            <Carregando texto="Carregando imagem original…" />
          ) : arquivo.isError ? (
            <div className="flex flex-col items-start gap-2">
              <FalhaConsulta erro={arquivo.error} />
              <Botao type="button" onClick={() => arquivo.refetch()} carregando={arquivo.isFetching}>Tentar novamente</Botao>
            </div>
          ) : (
            <VisualizadorAnalise blob={arquivo.data.blob} orientacao={arquivo.data.orientacao}
              original={{ largura: resultado?.largura ?? dadosFoto.largura, altura: resultado?.altura ?? dadosFoto.altura }}
              deteccoes={deteccoes} selecionada={selecionada} aoSelecionar={definirSelecionada}
              descricao={`Fotografia ${dadosFoto.foto_id.slice(0, 8)} com ${deteccoes.length} caixas de detecção`} />
          )}
        </Secao>

        <div className="flex flex-col gap-4">
          <Secao titulo="Análise" acoes={analise.data && <Selo rotulo={ESTADO_ANALISE[analise.data.estado_analise]} />}>
            {analise.isPending && <Carregando />}
            {analise.isError && <FalhaConsulta erro={analise.error} />}
            {analise.data && (
              <div className="flex flex-col gap-3">
                {acompanhando && !tempoEsgotado && <Aviso tom="info" titulo="Acompanhando processamento">Atualização automática a cada 4 s até o estado final.</Aviso>}
                {acompanhando && tempoEsgotado && (
                  <Aviso tom="atencao" titulo="Acompanhamento automático encerrado">
                    <Botao type="button" variante="fantasma" onClick={() => analise.refetch()}>Consultar novamente</Botao>
                  </Aviso>
                )}
                <details className="text-xs text-slate-600">
                  <summary className="cursor-pointer">Detalhes do processamento</summary>
                  <div className="mt-2"><ResumoTarefa analise={analise.data} /></div>
                </details>
                {resultado && (
                  <ListaDefinicao itens={[
                    ["Modelo", <span className="font-mono text-xs">{resultado.modelo} · limiar {resultado.limiar_confianca} · {resultado.tamanho_inferencia} px</span>],
                    ["Classes de interesse", resultado.classes_interesse.join(", ")],
                    ["OCR", <span className="flex flex-wrap items-center gap-1"><Selo rotulo={ESTADO_OCR[resultado.estado_ocr]} /> {resultado.versao_tesseract && <span className="text-xs text-slate-500">{resultado.versao_tesseract} ({resultado.idiomas_ocr})</span>}</span>],
                    ...(resultado.motivo_ocr ? [["Motivo", MOTIVO_OCR[resultado.motivo_ocr] ?? resultado.motivo_ocr] as [string, string]] : []),
                    ["Texto na imagem", resultado.texto_ocr ? <span className="whitespace-pre-wrap font-mono text-xs">{resultado.texto_ocr}</span> : "—"],
                    ["Duração", `${resultado.duracao_ms} ms`],
                    ["Concluída em", formatarInstante(resultado.concluido_em)],
                  ]} />
                )}
              </div>
            )}
          </Secao>

          {resultado && (
            <Secao titulo={`Detecções (${deteccoes.length})`}>
              {deteccoes.length === 0 ? (
                <Vazio titulo="Nenhuma detecção acima do limiar" detalhe={`Classes: ${resultado.classes_interesse.join(", ")}`} />
              ) : (
                <ul className="flex flex-col gap-2">
                  {deteccoes.map((deteccao) => (
                    <li key={deteccao.indice}>
                      <button type="button" onClick={() => definirSelecionada(selecionada === deteccao.indice ? null : deteccao.indice)}
                        aria-pressed={selecionada === deteccao.indice}
                        className="flex w-full flex-col gap-1 rounded border border-slate-200 p-2 text-left text-sm hover:border-slate-400 aria-pressed:border-slate-700">
                        <span className="flex items-center justify-between gap-2">
                          <span className="flex items-center gap-2 font-medium">
                            <span aria-hidden className="inline-block h-3 w-3 rounded-sm" style={{ background: corDeteccao(deteccao.indice) }} />
                            #{deteccao.indice} {deteccao.classe}
                          </span>
                          <span className="tabular-nums text-xs text-slate-600" title="Escore de confiança do modelo, não acurácia garantida">escore {deteccao.confianca.toFixed(4)}</span>
                        </span>
                        <span className="font-mono text-[11px] text-slate-500">
                          x {deteccao.caixa.x_min.toFixed(0)}–{deteccao.caixa.x_max.toFixed(0)} · y {deteccao.caixa.y_min.toFixed(0)}–{deteccao.caixa.y_max.toFixed(0)} px
                        </span>
                        <span className="flex flex-wrap items-center gap-1 text-xs">
                          <Selo rotulo={ESTADO_OCR[deteccao.estado_ocr]} />
                          {deteccao.texto_ocr && <span className="font-mono">{deteccao.texto_ocr}</span>}
                          {deteccao.motivo_ocr && <span className="text-slate-500">{MOTIVO_OCR[deteccao.motivo_ocr]}</span>}
                        </span>
                      </button>
                    </li>
                  ))}
                </ul>
              )}
            </Secao>
          )}

          <AssociacaoAmbiental fotoId={dadosFoto.foto_id} armazenada={armazenada} />

          <Secao titulo="Metadados">
            <ListaDefinicao itens={[
              ["Captura", capturaReferencia ? formatarInstante(capturaReferencia) : "Horário não informado"],
              ["Envio", formatarInstante(dadosFoto.enviada_em)],
              ["Dimensões", `${dadosFoto.largura} × ${dadosFoto.altura} px`],
            ]} />
            <details className="mt-3 text-xs text-slate-600">
              <summary className="cursor-pointer">Detalhes técnicos</summary>
              <div className="mt-2"><MetadadosFotografia foto={dadosFoto} orientacao={arquivo.data?.orientacao} /></div>
            </details>
            {linkHistorico ? (
              <Link to={linkHistorico} className="mt-3 inline-block text-sm text-destaque underline">Sensores em ±3 h da captura</Link>
            ) : null}
          </Secao>
        </div>
      </div>
    </>
  );
}
