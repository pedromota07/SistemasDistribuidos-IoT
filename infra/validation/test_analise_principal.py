"""Teste de leitura em PostgreSQL migrado. Execute em um banco teste_interface_* vazio."""
from datetime import datetime, timedelta, timezone
import os
import unittest
from uuid import uuid4

from auth_service.banco_dados import conectar_banco
from auth_service.consulta_analises import RepositorioConsultaAnalises
from auth_service.consulta_painel import RepositorioPainel


class TestSelecaoPrincipal(unittest.TestCase):
    def test_estados_historico_paginacao_e_leitura_sem_efeitos(self):
        self.assertTrue(os.environ["NOME_BANCO_METADADOS"].startswith("teste_interface_"))
        casos = {
            "antiga": [("v1", "concluido")],
            "multiplas": [("ativa", "concluido"), ("v2", "concluido")],
            "recente": [("v1", "concluido"), ("v2", "concluido")],
            "refila": [("v1", "concluido"), ("ativa", "pendente")],
            "reprocessando": [("v1", "concluido"), ("ativa", "processando")],
            "refalha": [("v1", "concluido"), ("ativa", "erro")],
            "falha": [("v1", "erro")], "fila": [("ativa", "pendente")],
            "processando": [("ativa", "processando")],
            "inconsistente": [("ativa", "ausente")], "sem": [],
        }
        fotos = {}
        agora = datetime.now(timezone.utc)
        with conectar_banco(migracao=True) as con:
            self.assertEqual(con.execute("SELECT count(*) n FROM app.fotografias").fetchone()["n"], 0)
            usuario = con.execute("SELECT identificador FROM app.usuarios LIMIT 1").fetchone()["identificador"]
            for nome, tarefas in casos.items():
                foto = fotos[nome] = uuid4()
                con.execute("""INSERT INTO app.fotografias(foto_id,usuario_id,chave_objeto,mime,tamanho_bytes,
                    sha256,largura,altura,enviada_em,fonte_horario,estado_armazenamento,armazenado_em)
                    VALUES (%s,%s,%s,'image/jpeg',10,%s,10,10,now(),'ausente','armazenado',now())""",
                            (foto, usuario, f"originais/{usuario}/{foto}.jpg", "a"*64))
                for i, (versao, estado) in enumerate(tarefas):
                    fim = agora + timedelta(seconds=i) if estado in ("concluido","ausente","erro") else None
                    executando = estado == "processando"
                    con.execute("""INSERT INTO app.tarefas_analise(foto_id,versao_pipeline,estado,concluido_em,
                        erro_codigo,dono_reserva,reserva_expira_em) VALUES (%s,%s,%s,%s,%s,%s,%s)""",
                                (foto, versao, "concluido" if estado == "ausente" else estado, fim,
                                 "falha_inferencia" if estado == "erro" else None, "worker" if executando else None,
                                 agora + timedelta(hours=1) if executando else None))
                    if estado == "concluido":
                        con.execute("""INSERT INTO app.resultados_analise(foto_id,versao_pipeline,modelo,modelo_sha256,
                            limiar_confianca,tamanho_inferencia,classes_interesse,largura,altura,estado_ocr,
                            duracao_ms,processado_por,concluido_em) VALUES
                            (%s,%s,'historico.pt',%s,0.35,640,'{cup}',10,10,'nao_executado',10,'worker',%s)""",
                                    (foto, versao, "a"*64, fim))
        painel = RepositorioPainel(versao_pipeline="ativa")
        detalhes = RepositorioConsultaAnalises(versao_pipeline="ativa")
        pagina = painel.listar_fotografias(limite=3)
        itens = list(pagina.itens)
        while pagina.proximo_cursor:
            pagina = painel.listar_fotografias(limite=3, cursor=pagina.proximo_cursor)
            itens.extend(pagina.itens)
        self.assertEqual(len(itens), len(casos))
        por_id = {item.foto_id: item for item in itens}
        esperados = {"antiga":"v1", "multiplas":"ativa", "recente":"v2", "refila":"v1",
                     "reprocessando":"v1", "refalha":"v1"}
        for nome, versao in esperados.items():
            detalhe = detalhes.obter(fotos[nome])
            self.assertEqual((detalhe.versao_pipeline, detalhe.estado_analise), (versao, "concluido"))
            self.assertEqual(detalhe.resultado.deteccoes, [])
            self.assertEqual((por_id[fotos[nome]].estado_analise, por_id[fotos[nome]].quantidade_deteccoes),
                             ("concluido", 0))
        for nome, estado in {"falha":"erro","fila":"pendente","processando":"processando",
                             "inconsistente":"erro","sem":"nao_analisada"}.items():
            self.assertEqual(detalhes.obter(fotos[nome]).estado_analise, estado)
            self.assertEqual(por_id[fotos[nome]].estado_analise, estado)
        self.assertEqual(detalhes.obter(fotos["inconsistente"]).tarefa.erro_codigo, "resultado_ausente")
        # Resultado principal preservado; a tarefa da configuração ativa aparece à parte.
        self.assertEqual({nome: detalhes.obter(fotos[nome]).reprocessamento
                          for nome in ("antiga", "multiplas", "refila", "reprocessando", "refalha")},
                         {"antiga": None, "multiplas": None, "refila": "pendente",
                          "reprocessando": "processando", "refalha": None})
        self.assertEqual(detalhes.obter(fotos["refalha"], "ativa").estado_analise, "erro")
        self.assertEqual(detalhes.obter(fotos["multiplas"], "v2").versao_pipeline, "v2")
        self.assertEqual(len(painel.listar_fotografias(estado_analise="concluido").itens), len(esperados))
        self.assertEqual(painel.resumo()["analise"]["concluido"], len(esperados))
        _, _, historico, _ = painel.fotografias_no_periodo(agora-timedelta(days=1), agora+timedelta(days=1))
        self.assertEqual({f.foto_id:f.estado_analise for f in historico}, {f.foto_id:f.estado_analise for f in itens})
        with conectar_banco() as con:
            self.assertEqual(con.execute("SELECT count(*) n FROM app.tarefas_analise").fetchone()["n"],
                             sum(len(t) for t in casos.values()))


if __name__ == "__main__":
    unittest.main()
