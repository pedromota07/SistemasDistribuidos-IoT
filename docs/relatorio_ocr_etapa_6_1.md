# Relatório — Etapa 6.1: diagnóstico do OCR, persistência e simplificação

Data: 20/11/2026 · Branch `feat/monitoramento-agricola` (base `ea88c06`) · Alterações no working tree, sem commit nem push.

## 1. Estado inicial

- Árvore limpa, sem `CLAUDE.md`/`AGENTS.md`. Stack local ativa (Docker Desktop): `metadata-db`, `seaweedfs`, `auth-api`, `analise-imagens`, `influxdb`, `mosquitto`, `sensor-ingestor`.
- Banco `agricultura`: 6 fotografias reais, todas com análise `yolov8s-coco-tesseract-v1` concluída. Nenhuma tinha texto: 4 com `sem_texto` e 2 com `nao_executado`.
- Divergências entre documentação e ambiente:
  - **Migração 005 ausente no banco principal.** O banco registrava apenas 002–004. O próprio `docs/analise_imagens.md` dizia que a 005 "deve ser aplicada antes de atualizar a API e o worker" e que a revisão anterior não a aplicou.
  - **Contêineres em execução anteriores ao HEAD.** As imagens tinham 32 h e eram anteriores ao código que grava `maximo_tentativas`; por isso a falta da 005 não aparecia.
  - Coordenadas "sem rotação EXIF": a documentação estava correta para a v1, mas essa escolha também prejudicava a detecção (ver §2).

## 2. Reprodução e causa

**Limitação: o texto esperado não foi informado.** Nem a fotografia problemática nem o texto esperado foram indicados. O diagnóstico usou os originais das 6 fotos do SeaweedFS (lidos com a credencial `reader` do worker, conferidos por tamanho e SHA-256, mantidos apenas localmente). O texto esperado foi inferido pela inspeção visual de cada foto. Por isso, **não declaro reproduzido o caso relatado por você**. Declaro reproduzida a falha em fotos reais com texto visível.

| Foto | Texto visível | v1 no banco | Destaque |
| --- | --- | --- | --- |
| 7b1aae92 | "CACTO" (etiqueta branca sobre o vaso) | `sem_texto` | Faz parte dos pixels do arquivo enviado (etiqueta do editor do celular), não é marcação da interface |
| 08c3275a | "CACTO" manuscrito em papel pautado | `sem_texto` | Faz parte da imagem |
| 31f9ffdd | "EY / Building a better working world" (adesivo) | `sem_texto` | Faz parte da imagem |
| 478d92d4, 5c2a42c4 | "P" pintado; EXIF `Orientation=6` | `sem_texto` / `nao_executado` | Faz parte da imagem |
| d511694e | logotipo "UFRRJ…" | `nao_executado` | Faz parte da imagem |

Não existe interface visual no projeto. Portanto, nenhuma marcação pode ter sido adicionada depois.

### Rastreio

Fiz o rastreio pela cadeia completa: upload → objeto → tarefa → imagem/recortes → saída bruta do Tesseract → filtro → banco → API.

| Etapa | Resultado |
| --- | --- |
| Objeto original | Íntegro: o SHA-256 confere com `app.fotografias` |
| Tarefa e transação | Uma tentativa por foto, sem erro nem retentativa; resultado e detecções gravados na mesma transação |
| **Saída bruta do Tesseract** (`--psm 3`, foto inteira e recortes do YOLO) | **Zero palavras** em 7b1aae92, 08c3275a e 31f9ffdd, antes de qualquer filtro |
| Filtro de confiança (limiar 60) | Nada a descartar, logo não é a causa |
| Banco e API | Gravam e devolvem fielmente o que o OCR produziu; a persistência não é a causa |

### Causa 1 (comprovada): o OCR não localiza texto em fotografias de cena

O Tesseract é um OCR de documentos. Com recorte justo na linha de texto, o mesmo binário leu `CACTO` com confiança 91–93 (`--psm 6/7`) e `EY Building a better working world` com 80–97. Na foto inteira, ou no recorte do YOLO (que enquadra o vaso, não o texto), a segmentação do `--psm 3` não acha nenhum bloco de texto.

### Causa 2 (comprovada): a orientação EXIF era ignorada por YOLO e OCR

Fotos de celular chegam com `Orientation=6`.

- **OCR:** a placa de prova gravada deitada virou `ALVWOL CL ALOT / VANLSA`, salvo como `texto_encontrado`. É texto falso. Em pé, a mesma placa dá `ESTUFA A / LOTE 12 TOMATE`.
- **YOLO:** a cena composta deitada teve **0 detecções**, então o OCR ficou `nao_executado`. Em pé, teve 4 detecções. Na foto 478d92d4, a confiança do `cup` subiu de 0,59 para 0,81.

### Outros pontos verificados

- **Dependência do YOLO:** confirmada. d511694e (logo) e 5c2a42c4 ficam `nao_executado` porque não há `cup`, `vase` ou `potted plant`; o motivo não era identificável pela API.
- **Versão consultada:** a API lê a versão configurada. Porém `estado_analise` vinha de `app.fotografias`, que acompanha a tarefa alterada por último, de **qualquer** versão.

## 3. Correção (pipeline `yolov8s-coco-tesseract-v2`)

| Arquivo | Mudança |
| --- | --- |
| `services/analise-imagens/analise_imagens/reconhecimento_texto.py` | `reconhecer_cena` faz duas leituras. **(1)** A imagem inteira com `--psm 3`, como antes, com o lado limitado a 1600 px. **(2)** Linhas candidatas localizadas com OpenCV: gradiente morfológico, fechamento horizontal, contornos `RETR_LIST` e densidade por imagem integral, até 24 linhas. Cada linha é recortada do original com altura de cerca de 48 px. As linhas são empilhadas numa montagem e lidas numa **única** chamada `--psm 11`. Cada palavra volta à sua linha pela posição vertical. Uma linha só é aceita se tiver uma palavra com 3+ alfanuméricos acima do limiar. Linhas já presentes no texto da imagem inteira não se repetem. Falha em qualquer chamada resulta em `erro`, nunca em texto parcial. |
| `services/analise-imagens/analise_imagens/processador_imagens.py` | O EXIF é aplicado antes do YOLO e do OCR. As caixas voltam aos pixels **armazenados** (`caixa_armazenada`), então o contrato do banco e da API foi preservado. O OCR continua condicionado à detecção. |
| `services/analise-imagens/analise_imagens/main.py` | `--ocr-direto` usa o mesmo caminho da v2. |
| `services/analise-imagens/requirements.txt` | `opencv-python==5.1.0.95` e `numpy==2.4.6` fixados nas versões que o Ultralytics já instalava (agora usadas diretamente). |
| `services/auth-api/auth_service/consulta_analises.py` | `motivo_ocr` ∈ `sem_deteccao_relevante`, `limite_regioes_ocr` (só quando o estado é `nao_executado`). `estado_analise` passa a vir da tarefa da versão consultada; foto armazenada sem tarefa dessa versão aparece como `pendente`. |
| Versão padrão (`configuracao.py`, `repositorio_fotografias.py`, Compose) | Passa a `…-v2`. |

**Mantidos:**

- `LIMIAR_CONFIANCA_OCR=60` e o contrato do OCR;
- os quatro estados (`nao_executado`, `sem_texto`, `texto_encontrado`, `erro`);
- a separação entre API e worker;
- nenhum serviço, broker ou framework novo;
- nenhuma foto enviada para fora do ambiente.

### Alternativas medidas e rejeitadas

| Alternativa | Evidência |
| --- | --- |
| Baixar o limiar | Não havia palavra para recuperar |
| `--psm 11` ou `--psm 6` na foto inteira | Lixo, e a palavra não aparece |
| Candidatas em bloco com `--psm 6` | Texto falso (`Ao`, `AS`, `xd`, `La`, `Ed`) e até 66 s por imagem |
| Uma chamada `--psm 7` por linha | Estoura o tempo: os idiomas são carregados a cada processo; o orçamento de 20 s virava `erro` |
| Montagem com `--psm 6` ou `--psm 4` | Texto falso (`weer`, `nas`, `EEE`, `‘ASOS`) |
| Contornos só externos | A borda de uma etiqueta escondia o texto dentro dela (densidade 0,13) |

### Reprocessamento

Ao mudar a versão, a reconciliação do worker cria uma tarefa v2 por foto (`ON CONFLICT DO NOTHING`). Os resultados v1 ficam intactos e continuam consultáveis configurando a API com `VERSAO_PIPELINE_ANALISE=yolov8s-coco-tesseract-v1`.

### Operação no banco local

Apliquei a migração **005** pelo passo documentado (`docker compose --profile tools run --rm --no-deps migracao-usuarios`).

- É aditiva: só concede `GRANT INSERT (maximo_tentativas)`.
- As checksums de 002–004 foram conferidas.
- Sem ela, o worker do código atual cai na partida (`permission denied for table tarefas_analise`) e o upload falharia.

## 4. Arquitetura

### Inventário

129 arquivos rastreados:

| Categoria | Arquivos |
| --- | --- |
| Execução (Python dos serviços) | 40 |
| Testes | 22 |
| Scripts | 16 |
| Configuração e infraestrutura | 33 |
| Documentação | 18 (4 relatórios de etapa com ~1.170 linhas, mais o diagnóstico com 374) |

### Achados

- **Grafo de imports:** acíclico na API e no worker; não há dependência circular nem módulo que só repasse chamadas. Há uma inversão leve: `banco_dados` importa `usuarios`.
- **Duplicações reais:**
  - **Versão do pipeline em 4 lugares.** Se divergir, a API passa a ler uma versão que o worker não produz. *Consolidada.*
  - **Dois armazenamentos de objetos:** MinIO (`camera-producer`, `test_camera_e2e.py`, `test_infra.py`, `init_env.py`) e SeaweedFS (fotografias).
  - **Três inicializadores de ambiente em cadeia:** `init_env.py` → `init_auth_env.py` (migração de `.env` antigo) → `inicializar_ambiente_local.py`.
  - **Validações em dois padrões:** `scripts/test_*_e2e.py` (legado, em inglês) e `scripts/validar_*.py` + `infra/validation/test_integracao_*.py`.
- **Nome enganoso:** `auth-api/auth_service` também serve sensores, fotografias e análises.

### Mapa proposto

Arquivo atual → destino → justificativa → impacto.

| Arquivo atual | Destino | Justificativa | Impacto |
| --- | --- | --- | --- |
| `VERSAO_PIPELINE_ANALISE` duplicada no Compose (2×) | `x-versao-pipeline-analise` (âncora única) + teste de consistência código/Compose | Evita API e worker em versões diferentes | **Feito**; o Compose renderizado ficou idêntico nos 16 serviços |
| `scripts/init_auth_env.py` | Incorporar a `init_env.py`, ou remover após confirmar que não existe `.env` antigo | `init_env.py` já gera as chaves de autenticação | Médio: mexe na geração de credenciais; **não feito** |
| `scripts/init_env.py` + `inicializar_ambiente_local.py` | Um só inicializador idempotente | Hoje são duas etapas obrigatórias e em ordem | Médio; **não feito** |
| MinIO (`minio`, `minio-init`, `infra/minio/`, armazenamento de `camera-producer`) | SeaweedFS (identidade `uploader`) | Duas pilhas S3 para o mesmo tipo de dado | Alto: exige migrar a câmera e os testes; etapa própria |
| `scripts/test_*_e2e.py`, `scripts/test_infra.py` | `scripts/validar_*.py` (mesmo padrão: evidência em `.local/`, sem exclusão) | Dois estilos de validação | Médio; os testes não são eliminados, apenas portados |
| `docs/relatorio_*.md` (5 arquivos) | `docs/historico/` | Registros de etapa misturados à documentação viva | Baixo; exige ajustar links no README |
| `auth-api/auth_service` | Manter (renomear só com ganho real) | O rename quebraria imagens, Compose e imports sem benefício funcional | Nenhum agora |

Executei apenas a consolidação da versão, separada da correção do OCR.

## 5. Validação

### Testes reais (Tesseract 5.5.0, YOLOv8s, OpenCV 5.1.0; CPU 2, como no Compose)

- **Prova v1 × v2 em 10 imagens** (6 fotos reais e 4 amostras):
  - 7b1aae92 passou de `sem_texto` para `texto_encontrado` (`CACTO`);
  - as outras 9 imagens mantiveram estado e texto, inclusive por região;
  - **nenhum texto falso**: COCO, fotos de plantas, piso e folhagem continuam com `sem_texto`.
- **Cena composta gravada deitada (`Orientation=6`):**
  - v1: 0 detecções, `nao_executado`;
  - v2: 4 detecções, `ESTUFA A / LOTE 12 VASOS`, com caixas dentro da imagem armazenada e conferidas manualmente.
- **Placa deitada (OCR direto):** `ALVWOL CL ALOT` (v1) → `ESTUFA A / LOTE 12 TOMATE` (v2).
- **Stack real (banco `agricultura`):**
  - reconciliação: 6 tarefas v2 criadas e 6 concluídas, uma tentativa cada (8–42 s por foto);
  - API (código atual, banco real, JWT efêmero): 7b1aae92 → `CACTO`; d511694e e 5c2a42c4 → `nao_executado` com `motivo_ocr=sem_deteccao_relevante`; sem token → 401;
  - **v1 preservada:** o md5 das linhas v1 é idêntico antes e depois;
  - API configurada para v1 devolve os resultados v1;
  - sem duplicatas `(foto_id, versao_pipeline)`.
- **Idempotência:** recriar o worker com a imagem final não criou tarefas nem alterou resultados (diff vazio).
- **Reinício controlado** (`restart` de `metadata-db`, `seaweedfs`, `auth-api` e `analise-imagens`): banco, API e lista de volumes iguais aos de antes. Nenhum volume removido.
- **`scripts/validar_analises.py`:** aprovado.
  - integração com 13 testes em banco isolado e SeaweedFS real;
  - worker real na v2;
  - verificação pela API;
  - provas `--verificar`, `--prova-real` e `--ocr-direto`.
  - Evidência: `.local/validacao-analises-c70fca238cad4d7d85c746e461c19768.json`.

  Na primeira execução, 2 testes falharam porque o OCR simulado da integração não tinha `reconhecer_cena`. Corrigi o simulador.

### Testes simulados (unitários)

Raiz 24, auth-api 96, camera-producer 8, analise-imagens 44, todos aprovados.

- No interpretador da imagem de validação, 1 teste é pulado porque o OpenCV não está instalado lá; na imagem do worker, os 44 rodam.
- Testes novos cobrem:
  - etiqueta lida só pela linha candidata;
  - ruído real rejeitado;
  - deduplicação de linhas;
  - falha e tempo esgotado resultando em `erro`;
  - localizador real com borda de etiqueta;
  - as 8 orientações EXIF voltando ao pixel exato;
  - `motivo_ocr`;
  - estado por versão;
  - consistência da versão entre Compose, API e worker.

### Não executado

- O caso com o **texto esperado indicado por você**.
- Upload novo pela rota HTTP no banco principal (evitei acrescentar dados de teste a ele; o upload foi coberto pela integração isolada).
- Chamada ao servidor HTTP em execução: usei o app FastAPI em processo, com o banco real.

## 6. Limitações e pendências

- **Sem leitura na v2:**
  - adesivo "EY" (texto com cerca de 7 px de altura; a imagem inteira ampliada 2× o leria, mas isso não foi adotado sem mais evidência);
  - "CACTO" manuscrito sobre papel pautado;
  - letra isolada "P".
- **OCR condicionado:** o logotipo UFRRJ seria lido perfeitamente, mas o OCR continua dependente de `cup`, `vase` ou `potted plant`. Mudar isso é decisão de requisito.
- **Amostra pequena:** 10 imagens. Os parâmetros do localizador (24 linhas, densidade de 0,25–0,9, lado de 1600 px) precisam de um conjunto maior com rótulos.
- **Tempo:** varia muito com a carga do host. Uma foto de 12 MP levou 42 s no worker real, ainda dentro da reserva de 300 s.
- **`fotografias.estado_analise`** continua refletindo a última versão alterada. A API corrige isso na resposta, mas consultas SQL diretas não.
- O `.local/` acumulou novos bancos de prova (`teste_analises_*`) e prefixos `testes/` no SeaweedFS, mantidos por política de não exclusão.

## 7. Prontidão

- **Pronto para commit e revisão:** a correção do OCR (v2), a consolidação da versão e a documentação. Sugiro dois commits separados: (1) OCR + API + testes + docs; (2) âncora da versão no Compose + teste.
- **Não pronto para a consulta temporal integrada.** No ambiente local, o InfluxDB está ativo, mas o bucket `sensores` (retenção de 7 dias) **não tem nenhum ponto** porque o `sensor-simulator` não está em execução. Além disso, `URL_INFLUX_LEITURA` (Influx remoto) não está configurada e `UNIDADES_INFLUX_CONFIRMADAS=false`.

## 8. Prompt da etapa seguinte

```
ETAPA 7 — Consulta temporal integrada (sensores × fotografias), sem interface visual

Contexto
A Etapa 6.1 deixou o pipeline de análise em yolov8s-coco-tesseract-v2 (OCR de cena,
EXIF aplicado, motivo_ocr na API) e a migração 005 aplicada ao banco local. Relatório:
docs/relatorio_ocr_etapa_6_1.md. Estado do InfluxDB em 20/11/2026: serviço ativo,
bucket "sensores" com retenção de 168 h e ZERO pontos (sensor-simulator parado);
URL_INFLUX_LEITURA vazia; UNIDADES_INFLUX_CONFIRMADAS=false.

0. Pré-condições (bloqueios; não contorne)
- Confirme com o usuário a fonte dos dados: Influx local (simulador) ou o adaptador
  remoto somente leitura (URL_INFLUX_LEITURA). Sem resposta, use apenas o local e
  registre a limitação.
- Gere dados locais só por meios existentes (sensor-simulator/ingestor), registrando
  intervalo, medidas e quantidade de pontos. Não invente séries para fazer teste passar.
- Unidades: mantenha UNIDADES_INFLUX_CONFIRMADAS=false até haver confirmação externa;
  a resposta deve sinalizar unidades não confirmadas.
- Confira app.migracoes antes de implantar qualquer imagem nova.

1. Contrato
- Defina a rota de consulta integrada: dado foto_id (ou intervalo), devolver leituras
  de sensores numa janela em torno de capturada_em_utc. Use apenas capturada_em_utc
  (fonte_horario exif_com_fuso); fotos sem fuso ou sem EXIF devem ter o motivo
  explícito, sem assumir fuso.
- Janela, limites de pontos e agregação configuráveis e validados; resposta limitada.
- Reaproveite cliente_influxdb.py e consulta_sensores.py; não crie serviço novo.

2. Implementação
- Somente leitura no Influx e no PostgreSQL; permissões atuais (cliente/administrador).
- Análise retornada é a da versão configurada; não misture versões.

3. Validação
- Teste real com dados presentes e ausentes, foto sem fuso, janela vazia, limites.
- Separe testes reais, simulados e não executados.
- Sem push, sem VPS, sem exclusão de volumes, sem interface visual.

Entrega: relatório único com contrato, evidências, testes, limitações e prontidão.
```
