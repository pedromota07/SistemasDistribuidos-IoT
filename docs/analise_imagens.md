# Análise de imagens: YOLOv8 e Tesseract, assíncrona e durável

Atualização: 19/11/2026. Implementado e validado localmente, com inferência **real**
de YOLOv8 e Tesseract em contêiner CPU. Registro da execução:
[relatório da análise de imagens](relatorio_analise_imagens.md).

Fora do escopo: consulta integrada por período com sensores, interface visual,
GPU e treinamento de modelos.

## Visão geral

```mermaid
sequenceDiagram
    participant A as Administrador
    participant API as auth-api
    participant P as PostgreSQL
    participant S as SeaweedFS
    participant W as analise-imagens (worker)
    A->>API: POST /api/fotografias
    API->>P: INSERT fotografia (reservado)
    API->>S: PUT condicional (uploader)
    API->>P: TRANSAÇÃO: UPDATE armazenado + INSERT tarefa (pendente)
    API-->>A: 201 (não espera a IA)
    loop a cada poucos segundos
        W->>P: reclamar tarefa (FOR UPDATE SKIP LOCKED, reserva com prazo)
        W->>S: GET original (reader) + conferir tamanho/SHA-256
        W->>W: YOLOv8 (CPU) → se houver cup/vase/potted plant → Tesseract
        W->>P: TRANSAÇÃO: resultado + detecções + tarefa concluída (se ainda dono)
    end
    A->>API: GET /api/fotografias/{id}/analise
    API->>P: SELECT (sem inferência)
```

O upload termina quando a foto está guardada e a tarefa está **registrada na mesma
transação** que confirma o armazenamento. A inferência ocorre depois, em outro
processo. Se o worker estiver parado, a tarefa espera; nada se perde.

## Componentes

| Onde | Arquivo | Papel |
| --- | --- | --- |
| API | `auth_service/repositorio_fotografias.py` | `marcar_armazenada()` confirma a foto e insere a tarefa na mesma transação |
| API | `auth_service/consulta_analises.py` | Leitura de tarefa, resultado e detecções; modelo público |
| API | `auth_service/main.py` | `GET /api/fotografias/{foto_id}/analise` |
| Worker | `analise_imagens/configuracao.py` | Variáveis, limites, recusa de segredos de escrita/administração |
| Worker | `analise_imagens/repositorio_analises.py` | Reconciliação, reclamação, conclusão condicionada, falha com backoff |
| Worker | `analise_imagens/leitor_fotografias.py` | GET S3 com `reader`; confere tamanho e SHA-256 |
| Worker | `analise_imagens/processador_imagens.py` | Valida a imagem; YOLO; OCR só com detecção relevante |
| Worker | `analise_imagens/deteccao_objetos.py` | YOLOv8 CPU, pesos conferidos por SHA-256, conversão de caixas |
| Worker | `analise_imagens/reconhecimento_texto.py` | Tesseract por processo filho, TSV com confiança, tempo limite |
| Worker | `analise_imagens/tarefas_analise.py` | Ciclo do worker, classificação de falhas, logs seguros |
| Worker | `analise_imagens/main.py` | Laço, `--uma-vez`, `--verificar`, `--prova-real`, `--ocr-direto` |
| Banco | `infra/postgres/migracoes/004_criar_analises.sql` | Tabelas, gatilhos, papel `metadata_worker` e privilégios |

## Modelo de dados

- `app.tarefas_analise`: `tarefa_id`, `foto_id`, `versao_pipeline` (`UNIQUE(foto_id, versao_pipeline)`),
  `estado` (`pendente`, `processando`, `concluido`, `erro`), `tentativas`, `maximo_tentativas`,
  `proxima_execucao`, `dono_reserva`, `reserva_expira_em`, `erro_codigo`, `criado_em`, `iniciado_em`,
  `concluido_em`, `atualizado_em`.
- `app.resultados_analise`: um por `(foto_id, versao_pipeline)`, com modelo e SHA-256 dos pesos,
  limiar, tamanho de inferência, classes, dimensões, `estado_ocr`/`texto_ocr` da imagem inteira,
  idiomas, versão do Tesseract, duração e worker.
- `app.deteccoes_analise`: `indice`, `classe`, `confianca` (0–1), caixa `x_min, y_min, x_max, y_max`
  em pixels da imagem armazenada, `estado_ocr`/`texto_ocr` da região.

`estado_ocr` ∈ `nao_executado` (sem detecção relevante), `texto_encontrado`, `sem_texto`, `erro`.
`sem_texto` não é erro.

Gatilhos: `proteger_tarefa_analise` torna a tarefa concluída imutável;
`sincronizar_estado_analise` (SECURITY DEFINER, `search_path` fixo) copia o estado da tarefa para
`app.fotografias.estado_analise` **na mesma transação**, sem que API ou worker tenham `UPDATE`
direto nessa coluna.

## Concorrência, reserva e retentativas

| Mecanismo | Implementação |
| --- | --- |
| Reclamação segura | `SELECT ... FOR UPDATE SKIP LOCKED LIMIT 1` + `UPDATE` na mesma transação curta |
| Reserva | `dono_reserva` + `reserva_expira_em = now() + DURACAO_RESERVA_SEGUNDOS` (padrão 300 s) |
| Queda do worker | Tarefa `processando` com reserva vencida volta a ser reclamável; `tentativas` aumenta |
| Worker atrasado | Conclusão só grava se `dono_reserva` ainda for ele; senão, rollback e nenhum resultado |
| Tentativas | `MAXIMO_TENTATIVAS_ANALISE` (padrão 3, de 1 a 10), persistido na criação pela API ou reconciliação do worker; contadas na reclamação |
| Backoff | `30 s · 2^(n−1)`, máximo 900 s (30, 60, 120 s ...) |
| Transitória | S3 indisponível, falha de inferência, memória, OCR com erro → volta a `pendente` |
| Permanente | Objeto ausente, objeto divergente, imagem inválida, foto não armazenada → `erro` imediato |
| Esgotada | Reserva vencida sem tentativas restantes → `erro`/`reserva_expirada` (foto não fica eternamente `processando`) |
| Duplicação | `UNIQUE(foto_id, versao_pipeline)` + `ON CONFLICT DO NOTHING` |
| Backfill | Na partida e a cada 300 s: fotos `armazenado` sem tarefa ganham uma (idempotente; ignora `reservado`/`erro`) |

A execução é **ao menos uma vez**: um worker que cai depois de reclamar pode ter feito parte do
trabalho, e outro repete. O efeito lógico no banco é único. Não há garantia de execução física
exatamente uma vez.

Erro de OCR em tentativa intermediária força nova tentativa. Na última, o resultado é gravado com
`estado_ocr='erro'` e a tarefa termina em `erro`/`ocr_falhou`, preservando as detecções.

## YOLOv8

- Pesos `yolov8s.pt` (Ultralytics, COCO, licença **AGPL-3.0**), baixados **no build** de
  `github.com/ultralytics/assets/releases/download/v8.2.0/yolov8s.pt` e conferidos por SHA-256
  `1f47a78bf100391c2a140b7ac73a1caae18c32779be7d310658112f7ac9aa78a`. O hash foi registrado no
  primeiro download (confiança no primeiro uso) e é conferido de novo na partida do worker.
- Ultralytics 8.3.40, PyTorch 2.5.1 **CPU**, sem CUDA. O worker roda numa rede interna sem
  internet: nenhum download em tempo de execução.
- Classes de interesse (nomes COCO): `cup`, `vase`, `potted plant`. Outras classes são descartadas.
- Limiar `LIMIAR_CONFIANCA_YOLO` (padrão 0,35); `TAMANHO_INFERENCIA_YOLO` 640.
- Caixas recortadas aos limites da imagem; caixas degeneradas ou não finitas descartadas.
  Coordenadas sem aplicar a rotação EXIF.
- Zero detecções é resultado válido: `concluido`, lista vazia, OCR `nao_executado`.

## Tesseract

- Tesseract 5.5.0 do sistema operacional da imagem, idiomas `por+eng` conferidos na partida
  (`tesseract --list-langs`).
- Executado somente se houver pelo menos uma detecção relevante: imagem inteira e cada região
  detectada (margem de 10%, até `MAXIMO_REGIOES_OCR`, padrão 10). Regiões pequenas são ampliadas 2×.
- Saída em TSV com confiança por palavra; palavras abaixo de `LIMIAR_CONFIANCA_OCR` (padrão 60)
  são descartadas. Isso eliminou ruído real (“5a eek:”) lido em folhagem.
- Tempo limite por chamada (`TEMPO_LIMITE_OCR_SEGUNDOS`, padrão 20), saída limitada a 256 KiB e
  10 000 caracteres, uma thread por processo. Falha ou tempo excedido → `erro`, nunca texto inventado.

## Rota de consulta

`GET /api/fotografias/{foto_id}/analise`, para `cliente` ou `administrador` (JWT humano). Exemplo
com valores fictícios:

```json
{
  "foto_id": "6f1c2a7e-0000-4000-8000-000000000001",
  "estado_analise": "concluido",
  "estado_armazenamento": "armazenado",
  "versao_pipeline": "yolov8s-coco-tesseract-v1",
  "tarefa": {"estado": "concluido", "tentativas": 1, "maximo_tentativas": 3,
             "criado_em": "2026-01-02T12:00:03.4Z", "iniciado_em": "2026-01-02T12:00:05.1Z",
             "concluido_em": "2026-01-02T12:00:08.6Z", "proxima_execucao": null,
             "erro_codigo": null, "reserva_expirada": false},
  "resultado": {"modelo": "yolov8s.pt", "modelo_sha256": "1f47…a78a", "limiar_confianca": 0.35,
                "tamanho_inferencia": 640, "classes_interesse": ["cup", "vase", "potted plant"],
                "largura": 640, "altura": 596, "estado_ocr": "texto_encontrado",
                "texto_ocr": "ESTUFA A\nLOTE 12 VASOS", "idiomas_ocr": "por+eng",
                "versao_tesseract": "tesseract 5.5.0", "duracao_ms": 3537,
                "concluido_em": "2026-01-02T12:00:08.6Z",
                "deteccoes": [{"indice": 0, "classe": "potted plant", "confianca": 0.557,
                               "caixa": {"x_min": 227.0, "y_min": 177.3, "x_max": 266.8, "y_max": 212.8},
                               "estado_ocr": "sem_texto", "texto_ocr": null}]}
}
```

`tarefa` é `null` se a foto ainda não foi confirmada; `resultado` é `null` até a conclusão.
`reserva_expirada: true` indica que um worker caiu e a tarefa aguarda retomada. A resposta não
contém chave S3, dono da reserva, credenciais ou EXIF. 401 sem JWT válido; 404 para foto
inexistente; 422 para UUID malformado. A rota apenas lê o banco.

## Segurança

- Worker: secrets `metadata_worker_password` e `seaweed_leitura_fotografias` apenas. Recusa iniciar
  se `seaweed_escrita_fotografias`, `seaweed_s3`, `metadata_admin_password` ou
  `metadata_app_password` estiverem montados.
- Papel `metadata_worker`: sem acesso a `app.usuarios`, ao dono da foto ou aos horários EXIF; sem
  `DELETE`, sem DDL. `metadata_app` não altera tarefas nem grava resultados.
- Rede `infra-v2-net` (interna): sem acesso à internet; fotos e texto não saem do ambiente.
- Contêiner somente leitura, `tmpfs /tmp` de 256 MiB, `mem_limit 2g`, `cpus 2`, `pids_limit 256`,
  `no-new-privileges`.
- Logs: tarefa, foto, tentativa, estado, código e duração. Nunca texto OCR, chave S3 ou segredo.

## Configuração (somente nomes)

`VERSAO_PIPELINE_ANALISE` (API e worker), `LIMIAR_CONFIANCA_YOLO`, `TAMANHO_INFERENCIA_YOLO`,
`CLASSES_INTERESSE`, `IDIOMAS_OCR`, `TEMPO_LIMITE_OCR_SEGUNDOS`, `LIMIAR_CONFIANCA_OCR`,
`MAXIMO_REGIOES_OCR`, `DURACAO_RESERVA_SEGUNDOS`, `MAXIMO_TENTATIVAS_ANALISE`, `THREADS_INFERENCIA`,
`ESPERA_BASE_RETENTATIVA_SEGUNDOS`, `ESPERA_MAXIMA_RETENTATIVA_SEGUNDOS`,
`INTERVALO_OCIOSIDADE_SEGUNDOS`, `INTERVALO_RECONCILIACAO_SEGUNDOS`. Secret novo
`.secrets/metadata-worker-password` (gerado por `scripts/inicializar_ambiente_local.py`).

## Operação

A migração aditiva `005_configurar_tentativas_analise.sql` deve ser aplicada antes de
atualizar a API e o worker. Ela permite gravar `MAXIMO_TENTATIVAS_ANALISE` (1 a 10,
padrão 3) na criação das tarefas, tanto pelo upload quanto pela reconciliação.
Tarefas existentes conservam seu limite original. API e worker recebem a mesma
variável no Compose; os checksums das migrações anteriores permanecem intactos.

Na revisão para versionamento, os 13 testes de integração de análises passaram em
um banco de prova exclusivo. O teste adicional verifica limites diferentes de 3,
preservação de tarefas existentes e encerramento após o número configurado de
tentativas. Essa revisão não aplicou a migração ao banco `agricultura` nem
reimplantou os serviços existentes.

```powershell
python -B scripts/inicializar_ambiente_local.py                       # cria metadata-worker-password
docker compose --profile tools build migracao-usuarios
docker compose --profile tools run --rm --no-deps migracao-usuarios   # aplica 004/005 e define a senha do worker
docker compose --profile infra-v2 up -d --build --wait metadata-db seaweedfs auth-api analise-imagens
docker compose --profile infra-v2 logs -f analise-imagens             # acompanhar (sem texto OCR)
python -B scripts/validar_analises.py                                 # integração + inferência real
```

`validar_analises.py` precisa das amostras em `.local/amostras-analise/` (ignoradas pelo Git):

| Arquivo | Origem | SHA-256 |
| --- | --- | --- |
| `coco_000000000139.jpg` | `http://images.cocodataset.org/val2017/000000000139.jpg` (COCO val2017; licença Flickr da imagem, uso local de teste) | `ffe0f0ce…b8a8d` |
| `placa_texto.png` | Gerada com Pillow: “ESTUFA A / LOTE 12 TOMATE” | `1cad23a6…4ce4` |
| `composta_cena_etiqueta.png` | Cena COCO + faixa “ESTUFA A / LOTE 12 VASOS” | `487bc515…16aa` |
