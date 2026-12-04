"""Seleção somente leitura da tarefa que representa cada fotografia (alias f)."""
from typing import Literal

EstadoAnalise = Literal["nao_analisada", "pendente", "processando", "concluido", "erro"]
ESTADO_PRINCIPAL = "COALESCE(t.estado_publico, 'nao_analisada')"


def juntar_analise(versao_exata=False):
    filtro = "AND a.versao_pipeline=%(versao)s" if versao_exata else ""
    return f"""
        LEFT JOIN LATERAL (
            SELECT a.*, CASE
                WHEN a.estado='concluido' AND (res.resultado_id IS NULL OR res.estado_ocr='erro') THEN 'erro'
                WHEN a.estado='processando' AND a.reserva_expira_em < now() THEN 'pendente'
                ELSE a.estado END AS estado_publico
            FROM app.tarefas_analise a
            LEFT JOIN app.resultados_analise res USING (foto_id, versao_pipeline)
            WHERE a.foto_id=f.foto_id {filtro}
            ORDER BY CASE
                WHEN a.estado='concluido' AND res.resultado_id IS NOT NULL AND res.estado_ocr <> 'erro'
                    THEN CASE WHEN a.versao_pipeline=%(versao)s THEN 0 ELSE 1 END
                WHEN a.estado='processando' AND a.reserva_expira_em >= now() THEN 2
                WHEN a.estado IN ('pendente','processando') THEN 3
                ELSE 4 END,
                COALESCE(res.concluido_em,a.concluido_em,a.atualizado_em) DESC, a.tarefa_id DESC
            LIMIT 1
        ) t ON true
    """
