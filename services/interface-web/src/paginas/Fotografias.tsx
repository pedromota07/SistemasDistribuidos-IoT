import { useState } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { INTERVALO_GALERIA_MS, useFotografias, type FiltrosFotografias } from "../api/consultas";
import type { ItemFotografia } from "../api/tipos";
import { Botao, Cabecalho, Carregando, Entrada, FalhaConsulta, Rotulo, Secao, Selecao, Selo, Vazio } from "../componentes/base";
import { CapturaCamera } from "../componentes/CapturaCamera";
import { EnvioFotografias } from "../componentes/EnvioFotografias";
import { MiniaturaProtegida } from "../componentes/ImagemProtegida";
import { useSessao } from "../sessao/ContextoSessao";
import { formatarHorarioCivil, formatarInstante, formatarInstanteNoDeslocamento, localParaRfc3339 } from "../util/datas";
import { ESTADO_ANALISE, ESTADO_ARMAZENAMENTO, FONTE_HORARIO, rotuloVersao } from "../util/rotulos";

function CartaoFotografia({ foto }: { foto: ItemFotografia }) {
  return (
    <Link to={`/fotografias/${foto.foto_id}`}
      className="group flex flex-col overflow-hidden rounded-md border border-slate-200 bg-white hover:border-slate-400 focus-visible:outline focus-visible:outline-2 focus-visible:outline-destaque">
      <MiniaturaProtegida fotoId={foto.foto_id} descricao={`Fotografia ${foto.foto_id.slice(0, 8)}`} armazenada={foto.estado_armazenamento === "armazenado"} />
      <div className="flex flex-col gap-1.5 p-2.5 text-xs">
        <div className="flex flex-wrap gap-1">
          <Selo rotulo={ESTADO_ANALISE[foto.estado_analise]} />
          {foto.estado_armazenamento !== "armazenado" && <Selo rotulo={ESTADO_ARMAZENAMENTO[foto.estado_armazenamento]} />}
        </div>
        <p className="text-slate-700">
          <span className="text-slate-500">Captura: </span>
          {foto.capturada_em_utc ? formatarInstante(foto.capturada_em_utc)
            : foto.capturada_em_local ? formatarHorarioCivil(foto.capturada_em_local, foto.offset_captura)
            : foto.captura_declarada_utc ? (
              <span title="Horário informado pelo relógio do aparelho no momento da captura">
                {formatarInstanteNoDeslocamento(foto.captura_declarada_utc, foto.offset_captura_declarada)}
                <span className="text-slate-500"> · navegador</span>
              </span>
            )
            : <span className="text-slate-500">{FONTE_HORARIO[foto.fonte_horario]?.texto}</span>}
        </p>
        <p className="text-slate-700"><span className="text-slate-500">Envio: </span>{formatarInstante(foto.enviada_em)}</p>
        <p className="text-slate-600">
          {foto.quantidade_deteccoes === null ? "Sem resultado nesta versão"
            : `${foto.quantidade_deteccoes} detecç${foto.quantidade_deteccoes === 1 ? "ão" : "ões"}${foto.texto_ocr_encontrado ? " · texto encontrado" : ""}`}
        </p>
      </div>
    </Link>
  );
}

export function Fotografias() {
  const { temPapel } = useSessao();
  const [busca, definirBusca] = useSearchParams();
  const filtros: FiltrosFotografias = {
    ordenar: (busca.get("ordenar") as FiltrosFotografias["ordenar"]) || "enviada_em",
    estado_analise: (busca.get("estado_analise") as FiltrosFotografias["estado_analise"]) || "",
    estado_armazenamento: (busca.get("estado_armazenamento") as FiltrosFotografias["estado_armazenamento"]) || "",
    inicio: busca.get("inicio") ?? undefined,
    fim: busca.get("fim") ?? undefined,
  };
  const [campos, definirCampos] = useState({ inicio: "", fim: "" });
  const consulta = useFotografias(filtros);
  const itens = consulta.data?.pages.flatMap((pagina) => pagina.itens) ?? [];
  const versao = consulta.data?.pages[0]?.versao_pipeline;

  const alterar = (chave: string, valor: string) => {
    const nova = new URLSearchParams(busca);
    if (valor) nova.set(chave, valor); else nova.delete(chave);
    definirBusca(nova, { replace: true });
  };

  const aplicarPeriodo = () => {
    const nova = new URLSearchParams(busca);
    const inicio = localParaRfc3339(campos.inicio);
    const fim = localParaRfc3339(campos.fim);
    if (inicio) nova.set("inicio", inicio); else nova.delete("inicio");
    if (fim) nova.set("fim", fim); else nova.delete("fim");
    definirBusca(nova, { replace: true });
  };

  return (
    <>
      <Cabecalho titulo="Fotografias"
        descricao={versao ? <>Estado da análise na versão <span className="font-mono">{rotuloVersao(versao)}</span></> : undefined}
        acoes={temPapel("administrador") ? <><CapturaCamera /><EnvioFotografias /></> : undefined} />
      <Secao className="mb-4">
        <div className="flex flex-wrap items-end gap-3">
          <Rotulo texto="Ordenar por">
            <Selecao value={filtros.ordenar} onChange={(e) => alterar("ordenar", e.target.value)}>
              <option value="enviada_em">Envio (mais recente)</option>
              <option value="capturada_em_utc">Captura EXIF com fuso</option>
            </Selecao>
          </Rotulo>
          <Rotulo texto="Análise">
            <Selecao value={filtros.estado_analise} onChange={(e) => alterar("estado_analise", e.target.value)}>
              <option value="">Todas</option>
              {Object.entries(ESTADO_ANALISE).map(([valor, rotulo]) => <option key={valor} value={valor}>{rotulo.texto}</option>)}
            </Selecao>
          </Rotulo>
          <Rotulo texto="Armazenamento">
            <Selecao value={filtros.estado_armazenamento} onChange={(e) => alterar("estado_armazenamento", e.target.value)}>
              <option value="">Todos</option>
              {Object.entries(ESTADO_ARMAZENAMENTO).map(([valor, rotulo]) => <option key={valor} value={valor}>{rotulo.texto}</option>)}
            </Selecao>
          </Rotulo>
          <Rotulo texto={filtros.ordenar === "enviada_em" ? "Enviadas desde" : "Capturadas desde"}>
            <Entrada type="datetime-local" value={campos.inicio} onChange={(e) => definirCampos({ ...campos, inicio: e.target.value })} />
          </Rotulo>
          <Rotulo texto="Até">
            <Entrada type="datetime-local" value={campos.fim} onChange={(e) => definirCampos({ ...campos, fim: e.target.value })} />
          </Rotulo>
          <Botao type="button" onClick={aplicarPeriodo}>Aplicar período</Botao>
        </div>
        {filtros.ordenar === "capturada_em_utc" && (
          <p className="mt-2 text-xs text-slate-500">Nesta ordenação aparecem apenas fotos com horário de captura EXIF com fuso.</p>
        )}
        <p className="mt-2 text-xs text-slate-500">
          Atualização automática a cada {INTERVALO_GALERIA_MS / 1000} s
          {consulta.dataUpdatedAt ? ` · última às ${new Date(consulta.dataUpdatedAt).toLocaleTimeString("pt-BR")}` : ""}
          {consulta.isFetching && !consulta.isFetchingNextPage && !consulta.isPending ? " · atualizando…" : ""}
        </p>
      </Secao>

      {consulta.isPending && <Carregando />}
      {consulta.isError && <FalhaConsulta erro={consulta.error} />}
      {consulta.isSuccess && itens.length === 0 && (
        <Secao><Vazio titulo="Nenhuma fotografia encontrada" detalhe="Ajuste os filtros ou envie fotografias (administradores)." /></Secao>
      )}
      {itens.length > 0 && (
        <>
          <ul className="grid grid-cols-1 gap-3 sm:grid-cols-2 lg:grid-cols-3 xl:grid-cols-4">
            {itens.map((foto) => <li key={foto.foto_id}><CartaoFotografia foto={foto} /></li>)}
          </ul>
          <div className="mt-4 flex items-center justify-center gap-3 text-sm text-slate-600">
            <span>{itens.length} exibidas</span>
            {consulta.hasNextPage && (
              <Botao type="button" onClick={() => consulta.fetchNextPage()} carregando={consulta.isFetchingNextPage}>Carregar mais</Botao>
            )}
          </div>
        </>
      )}
    </>
  );
}
