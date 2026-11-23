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
| Worker | `analise_imagens/processador_imagens.py` | Valida a imagem; YOLO; OCR (v3: também sem detecção, `OCR_SEM_DETECCAO`); texto localizado atribuído à região |
| Worker | `analise_imagens/deteccao_objetos.py` | YOLOv8 CPU, pesos conferidos por SHA-256, conversão de caixas |
| Worker | `analise_imagens/reconhecimento_texto.py` | Tesseract por processo filho, TSV com confiança, tempo limite; linhas candidatas e glifos grandes (v3) |
| Worker | `analise_imagens/tarefas_analise.py` | Ciclo do worker, classificação de falhas, logs seguros |
| Worker | `analise_imagens/main.py` | Laço, `--uma-vez`, `--verificar`, `--prova-real`, `--ocr-direto`, `--enfileirar-foto` |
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
inteira: o YOLO não encontrou classe de interesse e o worker roda com `OCR_SEM_DETECCAO=0`; na v3 o
padrão é `1` e a imagem inteira sempre passa pelo OCR) ou `limite_regioes_ocr` (região além de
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
- Desde a v2, a inferência roda na imagem **em pé** (tag EXIF `Orientation` aplicada); as caixas
  são convertidas de volta e persistidas em pixels da imagem **armazenada**, como antes. Fotos de
  celular chegam deitadas com `Orientation=6`: deitada, a cena composta de prova teve 0 detecções;
  em pé, 4.
- Zero detecções é resultado válido: `concluido`, lista vazia. Na v3 o OCR da imagem inteira roda
  mesmo assim (`OCR_SEM_DETECCAO=1`); com `0`, o OCR fica `nao_executado` como na v1/v2.

## Tesseract

- Tesseract 5.5.0 do sistema operacional da imagem, idiomas `por+eng` conferidos na partida
  (`tesseract --list-langs`).
- Imagem inteira: na v3, sempre (`OCR_SEM_DETECCAO=1`); na v1/v2, só com detecção relevante. Cada
  região detectada (margem de 10%, até `MAXIMO_REGIOES_OCR`, padrão 10) é lida com `--psm 3`;
  regiões pequenas são ampliadas 2×. Na v3 a região também recebe o texto das candidatas localizadas
  na imagem inteira cujo centro está dentro da caixa (sem nova leitura).
- Saída em TSV com confiança por palavra; palavras abaixo de `LIMIAR_CONFIANCA_OCR` (padrão 60)
  são descartadas. Isso eliminou ruído real (“5a eek:”) lido em folhagem.
- Tempo limite por chamada (`TEMPO_LIMITE_OCR_SEGUNDOS`, padrão 20), saída limitada a 256 KiB e
  10 000 caracteres, uma thread por processo. Falha ou tempo excedido → `erro`, nunca texto inventado.

### Fotografias de cena (pipeline v2)

O Tesseract é um OCR de documentos. Em fotografias reais, `--psm 3` sobre a foto inteira ou sobre
o recorte do objeto devolveu **zero palavras brutas** (antes de qualquer filtro) para uma etiqueta
nítida "CACTO"; recortada só na linha, a mesma etiqueta foi lida com confiança 91–93. A v2:

1. aplica a orientação EXIF antes do OCR (deitada, uma placa de prova virava `ALVWOL CL ALOT`
   gravado como `texto_encontrado`);
2. mantém o OCR da imagem inteira (`--psm 3`), com o lado maior limitado a 1600 px (mesmo texto
   nas amostras medidas; em 12 MP o tempo caiu de ~18 s para ~3,5 s, abaixo do limite de 20 s);
3. localiza **linhas candidatas** com OpenCV (gradiente morfológico, fechamento horizontal,
   contornos com proporção e densidade de texto; até 24 linhas), recorta cada uma do original com
   altura normalizada (~48 px) e lê todas numa **única** chamada `--psm 11` sobre uma montagem;
4. aceita uma linha só se houver ao menos uma palavra com 3+ caracteres alfanuméricos acima de
   `LIMIAR_CONFIANCA_OCR`; símbolos e sílabas soltas de textura (`|`, `=`, `Ao`, `xd`) não passam;
5. acrescenta ao texto da imagem inteira apenas linhas que ainda não estão nele.

O limiar de 60 **não** foi alterado: na falha investigada não havia palavra para descartar.
Alternativas medidas e rejeitadas: reduzir o limiar (nada a recuperar), `--psm 11`/`--psm 6` na
foto inteira (lixo, sem a palavra), candidatas em bloco com `--psm 6` (texto falso e até 66 s),
uma chamada `--psm 7` por linha (estourava o tempo: carga de idiomas a cada processo).

Limitações da v2 (as três últimas tratadas na v3, abaixo): texto muito pequeno (adesivo "EY …
working world" com ~7 px de altura), manuscrito sobre papel pautado, palavra manuscrita grande
("CASA"), letra isolada ("A", "P") e OCR condicionado à detecção de `cup`, `vase` ou `potted plant`.

### Palavras grandes e caracteres isolados (pipeline v3)

Diagnóstico completo: [relatório do diagnóstico do OCR](relatorio_diagnostico_ocr.md). Causa
medida: na palavra manuscrita "CASA" e na letra "A" de fita, o Tesseract devolvia **zero palavras**
com `--psm 3` (foto inteira e recorte do YOLO), e o localizador de linhas da v2 rejeitava a palavra
(densidade de bordas 0,03–0,22 < 0,25; letras soltas com `w < 1,5·h`). Recortada, a mesma palavra é
lida com confiança 95–96 em `--psm 6/7/8/11/13`; a letra, 96–97 em `--psm 7/8/10`. A v3 acrescenta:

1. `localizar_glifos`: componentes de tinta (máximo RGB → limiar adaptativo → componentes
   conexos) com geometria de letra, contraste ≥ 60 com o fundo ao redor, fundo uniforme (desvio ≤ 25),
   altura ≥ 16 px e sem encostar na borda; glifos vizinhos formam uma palavra. No máximo 4 candidatas.
2. Leitura da **máscara** dos glifos (tinta preta sobre branco, sem a vizinhança): palavra com
   `--psm 7` e a mesma regra de plausibilidade das linhas (3+ alfanuméricos ≥ limiar).
3. Glifo isolado: só se for grande (≥ 5 % do lado maior), com fundo muito uniforme (≤ 18) e sem
   forma de letra vizinha; aceito apenas se `--psm 10` e `--psm 8` concordarem num caractere
   maiúsculo ou dígito, ambos com confiança ≥ 85 e ≥ `LIMIAR_CONFIANCA_OCR`. Um falso "A" (94,6) numa mancha de sol no piso
   motivou essas regras.
4. OCR da imagem inteira também sem detecção relevante (`OCR_SEM_DETECCAO=1`, padrão).

Custo: 1 a 4 chamadas extras curtas ao Tesseract (~0,3–0,5 s cada) e ~0,1–0,9 s de localização.
`LIMIAR_CONFIANCA_OCR` continua 60. Limitações: "CACTO" a caneta em papel pautado (contraste 37–62,
letras fragmentadas; o Tesseract lê no máximo `CACTI` com confiança 44) e o "P" pintado continuam
sem leitura; texto muito pequeno segue dependendo do localizador de linhas.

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

A resposta descreve a versão configurada (`VERSAO_PIPELINE_ANALISE`): `estado_analise` vem da
tarefa **dessa** versão (o campo `app.fotografias.estado_analise` acompanha a tarefa alterada por
último, de qualquer versão). Foto armazenada ainda sem tarefa da versão aparece como `pendente`
até a reconciliação do worker.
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
`MAXIMO_REGIOES_OCR`, `OCR_SEM_DETECCAO` (`1`/`0`, padrão `1`), `DURACAO_RESERVA_SEGUNDOS`, `MAXIMO_TENTATIVAS_ANALISE`, `THREADS_INFERENCIA`,
`ESPERA_BASE_RETENTATIVA_SEGUNDOS`, `ESPERA_MAXIMA_RETENTATIVA_SEGUNDOS`,
`INTERVALO_OCIOSIDADE_SEGUNDOS`, `INTERVALO_RECONCILIACAO_SEGUNDOS`,
`RECONCILIAR_TAREFAS_ANALISE` (`1`/ `0`, padrão `1`). Secret novo
`.secrets/metadata-worker-password` (gerado por `scripts/inicializar_ambiente_local.py`).

## Versões e reprocessamento

| Versão | Mudança |
| --- | --- |
| `yolov8s-coco-tesseract-v1` | YOLO e OCR sobre os pixels armazenados; OCR `--psm 3` na imagem inteira e nas regiões |
| `yolov8s-coco-tesseract-v2` | Orientação EXIF antes de YOLO e OCR (caixas persistidas no espaço armazenado); linhas candidatas; lado do OCR limitado a 1600 px |
| `yolov8s-coco-tesseract-v3` | Glifos grandes (palavras e caracteres isolados); OCR também sem detecção relevante; texto localizado atribuído à região. YOLO inalterado |

A versão é definida **uma vez** no Compose (`x-versao-pipeline-analise`) e repassada à API e ao
worker; `tests/test_configuracao_infraestrutura.py` falha se os padrões do código divergirem.
Mudar a versão não apaga nada: na partida, a reconciliação cria uma tarefa da nova versão para cada
foto armazenada (`ON CONFLICT DO NOTHING`), e os resultados antigos ficam intactos e consultáveis
configurando a API com a versão anterior. Em 20/11/2026, as 6 fotos do banco `agricultura` foram
reprocessadas na v2 (uma tentativa cada); os resultados v1 continuaram idênticos (mesmo hash).

Para trocar a versão com controle do acervo, configure `RECONCILIAR_TAREFAS_ANALISE=0` antes de
iniciar o worker. Esse ajuste desativa a criação automática de tarefas para fotos já armazenadas.
O worker continua consumindo as tarefas que já estejam na fila da versão ativa, inclusive novos
uploads. Confira a fila da versão de destino antes de iniciar o serviço.

Para ativar a v3 com reprocessamento por foto, acrescente `compose.ocr-v3-controlado.yml`
por último aos arquivos Compose da instalação. Ele configura a API e o worker com a mesma
versão, desativa a reconciliação automática e mantém o OCR condicionado à detecção de uma
classe de interesse.

```powershell
$composeV3 = @('-f', 'docker-compose.yml', '-f', 'compose.ocr-v3-controlado.yml')
docker compose @composeV3 --profile infra-v2 build auth-api analise-imagens
docker compose @composeV3 --profile infra-v2 up -d --no-deps --no-build --wait auth-api analise-imagens
```

Inclua nessas chamadas o nome do projeto e os arquivos Compose que a instalação já usa.
Na consulta de análise, a API passa a devolver resultados da v3. Os resultados das versões
anteriores permanecem no PostgreSQL.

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

Na revisão para versionamento, os 13 testes de integração de análises passaram em
um banco de prova exclusivo. O teste adicional verifica limites diferentes de 3,
preservação de tarefas existentes e encerramento após o número configurado de
tentativas.

Em 20/11/2026 a 005 foi aplicada ao banco `agricultura` (002–004 conferidas). Até então, os
contêineres em execução eram anteriores ao código que grava `maximo_tentativas`; com o código atual
sem a 005, o worker cai na reconciliação (`permission denied for table tarefas_analise`) e o upload
falharia pelo mesmo motivo. Antes de implantar uma versão nova, confira `app.migracoes`.

```powershell
python -B scripts/inicializar_ambiente_local.py                       # cria metadata-worker-password
docker compose --profile infra-v2 up -d --wait metadata-db seaweedfs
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
