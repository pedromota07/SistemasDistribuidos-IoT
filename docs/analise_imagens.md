# Análise de imagens: YOLOv8 e Tesseract, assíncrona e durável

O worker lê originais no SeaweedFS, detecta objetos com YOLOv8s, extrai texto com Tesseract e persiste os resultados no PostgreSQL. A API expõe o resultado pelo UUID da foto e pela versão do pipeline.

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
        W->>W: YOLOv8 (CPU) + Tesseract (v3: com ou sem cup/vase/potted plant)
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
| Worker | `analise_imagens/processador_imagens.py` | Valida a imagem; YOLO; OCR somente após detecção válida (`OCR_SEM_DETECCAO=0` obrigatório; `-ocr-sempre` é só histórico); texto localizado atribuído à região |
| Worker | `analise_imagens/deteccao_objetos.py` | YOLOv8 CPU, pesos conferidos por SHA-256, conversão de caixas |
| Worker | `analise_imagens/reconhecimento_texto.py` | Tesseract por processo filho, TSV com confiança, tempo limite; linhas candidatas e glifos grandes (v3) |
| Worker | `analise_imagens/tarefas_analise.py` | Ciclo do worker, classificação de falhas, logs seguros |
| Worker | `analise_imagens/main.py` | Laço, `--uma-vez`, `--verificar`, `--prova-real` |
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

`estado_ocr` ∈ `nao_executado`, `texto_encontrado`, `sem_texto`, `erro`. `sem_texto` não é erro.
Quando o estado é `nao_executado`, a API informa `motivo_ocr`: `sem_deteccao_relevante` (imagem
inteira: o YOLO não encontrou classe de interesse e o worker roda com `OCR_SEM_DETECCAO=0`; na antiga
`v3-ocr-sempre`, só histórica, a imagem inteira passava sempre pelo OCR) ou `limite_regioes_ocr` (região além de
`MAXIMO_REGIOES_OCR`). O motivo é derivado dessas duas únicas condições do worker; não há coluna nova.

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

## Detector ativo

O perfil ativo `yoloworld-s-categorias-r2-ocr-det` usa YOLO-World v2-s em CPU a 640 px e supressão de caixas sobrepostas entre classes. Vasos (`flower pot`, `plant pot`, `planter`) são aceitos a partir de 0,05; `cup` e `potted plant`, a partir de 0,20. O resultado grava 0,05 como limiar mínimo; a regra por classe é identificada pela versão. A `r1` (limiar único 0,20) foi substituída antes de gravar resultados em produção: no teste do Open Images, a `r2` subiu a revocação de imagens com alguma das três categorias de 0,80 para 0,86 e a de vasos sem planta de 0,66 para 0,84, com 25 falsos positivos em 55 imagens negativas (eram 23). Os limiares foram escolhidos só no conjunto de desenvolvimento. A API apresenta `cup` como copo, `potted plant` como planta em vaso e `flower pot`, `plant pot` e `planter` como vaso de planta. Os prompts `vase`, `mug` e `bowl` ajudam a distinguir objetos semelhantes. A classe nativa, a caixa, a confiança e o SHA-256 do peso ficam disponíveis para auditoria.

## YOLOv8 COCO histórico

- Pesos `yolov8s.pt` (Ultralytics, COCO, licença **AGPL-3.0**), baixados **no build** de
  `github.com/ultralytics/assets/releases/download/v8.2.0/yolov8s.pt` e conferidos por SHA-256
  `1f47a78bf100391c2a140b7ac73a1caae18c32779be7d310658112f7ac9aa78a`. O hash foi registrado no
  primeiro download (confiança no primeiro uso) e é conferido de novo na partida do worker.
- Ultralytics 8.3.40, PyTorch 2.5.1 **CPU**, sem CUDA. O worker roda numa rede interna sem
  internet: nenhum download em tempo de execução.
- Classes de interesse (nomes COCO): `cup`, `vase`, `potted plant`. Outras classes são descartadas.
- Limiar `LIMIAR_CONFIANCA_YOLO` (padrão 0,35); `TAMANHO_INFERENCIA_YOLO` 640.
- Caixas recortadas aos limites da imagem; caixas degeneradas ou não finitas descartadas.
- Desde a v2, a inferência roda na imagem **em pé** (tag EXIF `Orientation` aplicada); as caixas
  são convertidas de volta e persistidas em pixels da imagem **armazenada**, como antes. Fotos de
  celular chegam deitadas com `Orientation=6`: deitada, a cena composta de prova teve 0 detecções;
  em pé, 4.
- Zero detecções é resultado válido: `concluido`, lista vazia. Com `OCR_SEM_DETECCAO=0`
  (padrão), o OCR fica `nao_executado`. O worker atual exige `OCR_SEM_DETECCAO=0`.

## Tesseract

- Tesseract 5.5.0 do sistema operacional da imagem, idiomas `por+eng` conferidos na partida
  (`tesseract --list-langs`).
- Imagem inteira: somente após uma detecção aceita pelo perfil. Cada
  região detectada (margem de 10%, até `MAXIMO_REGIOES_OCR`, padrão 10) é lida com `--psm 3`;
  regiões pequenas são ampliadas 2×. Na v3 a região também recebe o texto das candidatas localizadas
  na imagem inteira cujo centro está dentro da caixa (sem nova leitura).
- Saída em TSV com confiança por palavra; palavras abaixo de `LIMIAR_CONFIANCA_OCR` (padrão 60)
  são descartadas. Isso eliminou ruído real (“5a eek:”) lido em folhagem.
- Tempo limite por chamada (`TEMPO_LIMITE_OCR_SEGUNDOS`, padrão 20), saída limitada a 256 KiB e
  10 000 caracteres, uma thread por processo. Falha ou tempo excedido → `erro`, nunca texto inventado.

### Texto em fotografias

O pipeline corrige a orientação EXIF e limita o lado maior do OCR de quadro inteiro a 1600 px. O Tesseract usa `--psm 3` para esse quadro. O OpenCV localiza até 24 linhas candidatas, normaliza a altura das regiões e reúne os recortes em uma chamada `--psm 11`. Uma linha precisa de pelo menos uma palavra com três caracteres alfanuméricos acima do limiar de confiança.

### Palavras grandes e caracteres isolados

O pipeline v3 também procura glifos de alto contraste em fundo uniforme. Ele tenta ler até quatro candidatas, usando `--psm 7` em máscaras de palavras. Para um glifo isolado, `--psm 10` e `--psm 8` precisam concordar em uma letra maiúscula ou dígito, ambos acima do maior valor entre 85 e `LIMIAR_CONFIANCA_OCR`.

### Limitações

O Tesseract pode deixar de reconhecer letras pequenas, manuscritos em papel pautado e caracteres de baixo contraste. Na validação local em CPU, uma etiqueta impressa com **CACTO** foi reconhecida após localizar a linha. Os recortes de glifos recuperaram **CASA** e um **A** isolado nas amostras avaliadas. O manuscrito em papel pautado e um **P** pintado continuaram sem leitura confiável. Brilho e textura podem produzir falsos positivos. Com `OCR_SEM_DETECCAO=0`, a ausência de uma detecção válida impede o OCR. Essas observações são exemplos de comportamento, sem estimativa de acurácia geral.

## Rota de consulta

`GET /api/fotografias/{foto_id}/analise`, para `cliente` ou `administrador` (JWT humano). Exemplo
com valores fictícios:

```json
{
  "foto_id": "6f1c2a7e-0000-4000-8000-000000000001",
  "estado_analise": "concluido",
  "estado_armazenamento": "armazenado",
  "versao_pipeline": "yolov8s-coco-tesseract-v3",
  "tarefa": {"estado": "concluido", "tentativas": 1, "maximo_tentativas": 3,
             "criado_em": "2026-01-02T12:00:03.4Z", "iniciado_em": "2026-01-02T12:00:05.1Z",
             "concluido_em": "2026-01-02T12:00:08.6Z", "proxima_execucao": null,
             "erro_codigo": null, "reserva_expirada": false},
  "resultado": {"modelo": "yolov8s.pt", "modelo_sha256": "1f47…a78a", "limiar_confianca": 0.35,
                "tamanho_inferencia": 640, "classes_interesse": ["cup", "vase", "potted plant"],
                "largura": 640, "altura": 596, "estado_ocr": "texto_encontrado", "motivo_ocr": null,
                "texto_ocr": "ESTUFA A\nLOTE 12 VASOS", "idiomas_ocr": "por+eng",
                "versao_tesseract": "tesseract 5.5.0", "duracao_ms": 3537,
                "concluido_em": "2026-01-02T12:00:08.6Z",
                "deteccoes": [{"indice": 0, "classe": "potted plant", "confianca": 0.557,
                               "caixa": {"x_min": 227.0, "y_min": 177.3, "x_max": 266.8, "y_max": 212.8},
                               "estado_ocr": "sem_texto", "motivo_ocr": null, "texto_ocr": null}]}
}
```

Por padrão, a API escolhe o resultado concluído da configuração ativa ou o concluído mais recente. Sem conclusão válida, mostra uma execução com reserva vigente, uma tarefa pendente ou um erro, nessa ordem. Uma tarefa concluída sem resultado válido é exibida como erro. Sem tarefa, a foto aparece como `nao_analisada`. A mesma seleção alimenta a galeria, o painel e o histórico.
Use `?versao_pipeline=yolov8s-coco-tesseract-v3` para consultar a versão histórica exata.
`reserva_expirada: true` indica que um worker caiu e a tarefa aguarda retomada. A resposta não
contém chave S3, dono da reserva, credenciais ou EXIF. 401 sem JWT válido; 404 para foto
inexistente; 422 para UUID ou versão malformada. A rota apenas lê o banco.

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
`MAXIMO_REGIOES_OCR`, `OCR_SEM_DETECCAO` (valor aceito `0`), `DURACAO_RESERVA_SEGUNDOS`, `MAXIMO_TENTATIVAS_ANALISE`, `THREADS_INFERENCIA`,
`ESPERA_BASE_RETENTATIVA_SEGUNDOS`, `ESPERA_MAXIMA_RETENTATIVA_SEGUNDOS`,
`INTERVALO_OCIOSIDADE_SEGUNDOS`, `INTERVALO_RECONCILIACAO_SEGUNDOS`,
`RECONCILIAR_TAREFAS_ANALISE` (`1`/`0`, padrão `0`). Secret
`.secrets/metadata-worker-password` (gerado por `scripts/inicializar_ambiente_local.py`).

## Versões e reprocessamento

| Versão | Mudança |
| --- | --- |
| `yolov8s-coco-tesseract-v1` | YOLO e OCR sobre os pixels armazenados; OCR `--psm 3` na imagem inteira e nas regiões |
| `yolov8s-coco-tesseract-v2` | Orientação EXIF antes de YOLO e OCR (caixas persistidas no espaço armazenado); linhas candidatas; lado do OCR limitado a 1600 px |
| `yolov8s-coco-tesseract-v3` | Histórico com glifos grandes e texto localizado atribuído à região. O ID sozinho é ambíguo quanto ao modo de OCR |
| `yolov8s-coco-tesseract-v3-ocr-det` | `OCR_SEM_DETECCAO=0`. OCR condicionado à detecção de `cup`, `vase` ou `potted plant` |
| `yolov8s-coco-tesseract-v3-ocr-sempre` | `OCR_SEM_DETECCAO=1`. OCR da imagem inteira mesmo sem detecção relevante |
| `yoloworld-s-vasos-tesseract-v4-ocr-det` / `-ocr-sempre` | YOLO-World v2-s com vocabulário de vasos fixado no build (`yolo-vasos-v4.pt`); classes `flower pot`, `plant pot`, `planter`; limiar padrão 0,05. OCR igual à v3 |

### v4: detector de vasos (Etapa 4)

O COCO não tem a classe "vaso de planta": na v3, vasos pintados sem planta só eram encontrados como
`cup`, a mesma classe que dispara em canecas e xícaras. A v4 troca só o detector:

- Peso oficial `yolov8s-worldv2.pt` (SHA-256 conferido) recebe, no estágio `vocabulario` do Dockerfile,
  os embeddings CLIP dos prompts `flower pot`, `plant pot`, `planter`, `vase`, `cup`, `mug`, `bowl`
  ([ferramentas/fixar_vocabulario.py](../services/analise-imagens/ferramentas/fixar_vocabulario.py)).
  A gravação é determinística e o SHA do resultado é fixado no Dockerfile e no perfil do worker.
- A imagem final não contém CLIP nem git; o worker continua sem internet.
- `vase`, `cup`, `mug` e `bowl` existem no modelo só para absorver objetos parecidos: não são
  classes de interesse e nunca são persistidas.
- `LIMIAR_CONFIANCA_YOLO` e `CLASSES_INTERESSE` vazios valem o perfil da versão; com
  `OCR_SEM_DETECCAO=0` as classes precisam ser as do perfil.

Avaliação (Etapa 4, protocolo em [infra/benchmark-visao](../infra/benchmark-visao)): no teste do
Open Images V7 (300 imagens, usado uma vez), F1 de presença 0,91 contra 0,70 da v3 e AP50 da caixa
do vaso 0,38 contra 0,14; nas fotos do acervo, vaso encontrado em 14 de 18 contra 12 de 18. Carga
≈ 1,4 s, mediana ≈ 350 ms por imagem e pico ≈ 0,8 GiB com 2 CPUs.

Para voltar à v3 basta `VERSAO_PIPELINE_ANALISE=yolov8s-coco-tesseract-v3`: os dois pesos estão na
imagem. Resultados de uma versão nunca são apagados nem reescritos pela outra.

O Compose repassa a mesma versão base e o mesmo modo de OCR à API e ao worker. Eles acrescentam
o sufixo do modo à base ou validam o sufixo informado explicitamente. Se mudar outros parâmetros
que alteram a inferência, escolha uma base nova para identificar essa configuração. O modo
`0` valida as três classes do professor na partida do worker.

As versões históricas são consultáveis pelo ID original. O ID v3 histórico permanece ambíguo
quanto ao modo de OCR aplicado, pois o modo não era gravado ali. Confira tarefas pendentes da
versão anterior antes de trocar a versão ativa. A consulta histórica tem efeito apenas de leitura.

A criação automática de tarefas para fotos armazenadas sem nenhuma tarefa histórica exige `RECONCILIAR_TAREFAS_ANALISE=1`.
Mantenha o padrão `0` para enfileirar só os novos uploads e as fotos escolhidas. O worker
continua consumindo tarefas que já estejam na fila da versão ativa.

Para solicitar análise de uma foto existente usando seu próprio UUID, execute no contêiner do
worker configurado para a versão nova:

```powershell
docker compose --profile infra-v2 exec -T analise-imagens python -B -m analise_imagens.main --enfileirar-foto UUID_DA_FOTO
```

O comando cria uma tarefa para a versão do contêiner e preserva as tarefas e os resultados
anteriores. Se devolver `tarefas_criadas: 0`, a foto já tem tarefa nessa versão ou não está armazenada.

## Operação

A migração aditiva `005_configurar_tentativas_analise.sql` deve ser aplicada antes de
atualizar a API e o worker. Ela permite gravar `MAXIMO_TENTATIVAS_ANALISE` (1 a 10,
padrão 3) na criação das tarefas, tanto pelo upload quanto pela reconciliação.
Tarefas existentes conservam seu limite original. API e worker recebem a mesma
variável no Compose; os checksums das migrações anteriores permanecem intactos.

Antes de atualizar a API e o worker em uma instalação existente, confira as migrações aplicadas em `app.migracoes`. Use os comandos abaixo em um ambiente de desenvolvimento preparado conforme o [guia de armazenamento](operacao_armazenamento.md).

```powershell
python -B scripts/inicializar_ambiente_local.py                       # cria metadata-worker-password
docker compose --profile infra-v2 up -d --wait metadata-db seaweedfs
docker compose --profile tools build migracao-usuarios
docker compose --profile tools run --rm --no-deps migracao-usuarios   # aplica as migrações e configura o acesso do worker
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
