"""SQL do worker com o papel metadata_worker. Cada operação é uma transação curta.

Garantias:
- reclamação concorrente segura (FOR UPDATE SKIP LOCKED): duas réplicas nunca pegam a mesma tarefa;
- reserva com expiração: tarefa de worker que caiu volta a ser reclamável;
- conclusão condicionada ao dono da reserva: worker atrasado não grava sobre outro;
- UNIQUE(foto_id, versao_pipeline) + ON CONFLICT: repetição não duplica resultado lógico.
"""
import psycopg
from psycopg.rows import dict_row


def conectar(configuracao, senha):
    return psycopg.connect(host=configuracao.host_banco, dbname=configuracao.nome_banco, user="metadata_worker",
                           password=senha, connect_timeout=5, row_factory=dict_row,
                           options="-c statement_timeout=10000 -c lock_timeout=5000")


def espera_retentativa(tentativas, base, maximo):
    """Backoff exponencial: base·2^(n-1), limitado (30 s, 60 s, 120 s ... até o máximo)."""
    return min(maximo, base * (2 ** max(0, tentativas - 1)))


class RepositorioAnalises:
    def __init__(self, conexao, configuracao):
        self.conexao = conexao          # função sem argumentos que abre uma conexão nova
        self.configuracao = configuracao

    def reconciliar_tarefas(self, foto_id=None):
        """Enfileira fotos armazenadas sem tarefa desta versão, ou apenas o ID informado.

        Fotos reservadas ou com erro de armazenamento ficam fora da fila.
        """
        with self.conexao() as conexao:
            cursor = conexao.execute(
                "INSERT INTO app.tarefas_analise(foto_id, versao_pipeline, maximo_tentativas) "
                "SELECT f.foto_id, %s, %s FROM app.fotografias f WHERE f.estado_armazenamento='armazenado' "
                "AND (%s::uuid IS NOT NULL OR NOT EXISTS (SELECT 1 FROM app.tarefas_analise t WHERE t.foto_id=f.foto_id)) "
                "AND f.foto_id=COALESCE(%s::uuid, f.foto_id) "
                "ON CONFLICT (foto_id, versao_pipeline) DO NOTHING",
                (self.configuracao.versao_pipeline, self.configuracao.maximo_tentativas, foto_id, foto_id))
            return cursor.rowcount

    def encerrar_reservas_esgotadas(self):
        """Reserva expirada sem tentativas restantes vira erro: a foto não fica eternamente 'processando'."""
        with self.conexao() as conexao:
            return conexao.execute(
                "UPDATE app.tarefas_analise SET estado='erro', erro_codigo='reserva_expirada', concluido_em=now(), "
                "dono_reserva=NULL, reserva_expira_em=NULL "
                "WHERE versao_pipeline=%s AND estado='processando' AND reserva_expira_em < now() "
                "AND tentativas >= maximo_tentativas", (self.configuracao.versao_pipeline,)).rowcount

    def reclamar_tarefa(self):
        configuracao = self.configuracao
        with self.conexao() as conexao:
            tarefa = conexao.execute(
                "WITH candidata AS ("
                "  SELECT tarefa_id FROM app.tarefas_analise"
                "  WHERE versao_pipeline=%(versao)s AND tentativas < maximo_tentativas AND ("
                "    (estado='pendente' AND proxima_execucao <= now())"
                "    OR (estado='processando' AND reserva_expira_em < now()))"
                "  ORDER BY proxima_execucao, criado_em LIMIT 1 FOR UPDATE SKIP LOCKED)"
                " UPDATE app.tarefas_analise t SET estado='processando', tentativas=t.tentativas+1,"
                "   dono_reserva=%(dono)s, reserva_expira_em=now()+make_interval(secs=>%(reserva)s), iniciado_em=now()"
                " FROM candidata WHERE t.tarefa_id=candidata.tarefa_id RETURNING t.*",
                {"versao": configuracao.versao_pipeline, "dono": configuracao.dono,
                 "reserva": configuracao.duracao_reserva}).fetchone()
            if tarefa is None:
                return None
            fotografia = conexao.execute(
                "SELECT foto_id, chave_objeto, mime, tamanho_bytes, sha256, largura, altura, estado_armazenamento, "
                "bucket_objeto, versao_objeto "
                "FROM app.fotografias WHERE foto_id=%s", (tarefa["foto_id"],)).fetchone()
        return tarefa, fotografia

    def concluir(self, tarefa, resultado, deteccoes, estado_final="concluido", erro_codigo=None, versao_tesseract=None):
        """Grava resultado e encerra a tarefa numa transação; False se a reserva foi perdida."""
        configuracao = self.configuracao
        with self.conexao() as conexao:
            encerrada = conexao.execute(
                "UPDATE app.tarefas_analise SET estado=%s, erro_codigo=%s, concluido_em=now(), "
                "dono_reserva=NULL, reserva_expira_em=NULL "
                "WHERE tarefa_id=%s AND estado='processando' AND dono_reserva=%s RETURNING foto_id",
                (estado_final, erro_codigo, tarefa["tarefa_id"], configuracao.dono)).fetchone()
            if encerrada is None:
                conexao.rollback()
                return False
            ocr = resultado.ocr_imagem
            inserido = conexao.execute(
                "INSERT INTO app.resultados_analise(foto_id, versao_pipeline, modelo, modelo_sha256, limiar_confianca, "
                "tamanho_inferencia, classes_interesse, largura, altura, estado_ocr, texto_ocr, idiomas_ocr, "
                "versao_tesseract, duracao_ms, processado_por) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s) "
                "ON CONFLICT (foto_id, versao_pipeline) DO NOTHING RETURNING resultado_id",
                (tarefa["foto_id"], tarefa["versao_pipeline"], configuracao.nome_modelo, configuracao.sha256_modelo,
                 configuracao.limiar_confianca, configuracao.tamanho_inferencia, list(configuracao.classes_interesse),
                 resultado.largura, resultado.altura, resultado.estado_ocr, ocr.texto if ocr else None,
                 configuracao.idiomas_ocr if ocr else None, versao_tesseract if ocr else None,
                 resultado.duracao_ms, configuracao.dono)).fetchone()
            if inserido is not None:
                for indice, deteccao in enumerate(deteccoes):
                    ocr_regiao = resultado.ocr_regioes[indice] if indice < len(resultado.ocr_regioes) else None
                    conexao.execute(
                        "INSERT INTO app.deteccoes_analise(foto_id, versao_pipeline, indice, classe, confianca, "
                        "x_min, y_min, x_max, y_max, estado_ocr, texto_ocr) VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
                        (tarefa["foto_id"], tarefa["versao_pipeline"], indice, deteccao.classe, deteccao.confianca,
                         deteccao.x_min, deteccao.y_min, deteccao.x_max, deteccao.y_max,
                         ocr_regiao.estado if ocr_regiao else "nao_executado", ocr_regiao.texto if ocr_regiao else None))
        return True

    def registrar_falha(self, tarefa, codigo, permanente):
        """Devolve a tarefa à fila com backoff, ou encerra em erro se permanente/esgotada."""
        configuracao = self.configuracao
        esgotada = permanente or tarefa["tentativas"] >= tarefa["maximo_tentativas"]
        espera = espera_retentativa(tarefa["tentativas"], configuracao.espera_base_retentativa,
                                    configuracao.espera_maxima_retentativa)
        with self.conexao() as conexao:
            atualizada = conexao.execute(
                "UPDATE app.tarefas_analise SET estado=%s, erro_codigo=%s, dono_reserva=NULL, reserva_expira_em=NULL, "
                "concluido_em=CASE WHEN %s THEN now() END, "
                "proxima_execucao=CASE WHEN %s THEN proxima_execucao ELSE now()+make_interval(secs=>%s) END "
                "WHERE tarefa_id=%s AND estado='processando' AND dono_reserva=%s RETURNING estado",
                ("erro" if esgotada else "pendente", codigo, esgotada, esgotada, espera,
                 tarefa["tarefa_id"], configuracao.dono)).fetchone()
        return atualizada["estado"] if atualizada else None
