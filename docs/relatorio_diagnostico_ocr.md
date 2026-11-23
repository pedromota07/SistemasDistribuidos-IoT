# Relatório — diagnóstico e correção do OCR (pipeline `yolov8s-coco-tesseract-v3`)

Data: 22/11/2026 · Branch `feat/monitoramento-agricola` (HEAD `ea88c06`, com as alterações da Etapa 6.1 ainda não commitadas) · **Todas as alterações estão só no working tree, sem commit, push ou qualquer operação remota.**

Antes de qualquer edição, um checkpoint não destrutivo foi salvo em `.local/checkpoint-antes-diagnostico-ocr-20261122T144743/`. Ele contém o diff dos arquivos rastreados, os dois arquivos não rastreados e o HEAD. Os artefatos privados do diagnóstico (fotos, recortes, TSV bruto, tabelas completas) ficam em `.local/diagnosticos-ocr/`, pasta ignorada pelo Git. Este documento traz somente conclusões técnicas e medidas.

## 1. Causa-raiz observada

Método: as fotografias originais foram recuperadas do SeaweedFS **somente para leitura**, pela classe `LeitorFotografias` do worker com a credencial `reader`, e o SHA-256 de cada uma conferiu com `app.fotografias`. Os experimentos rodaram num contêiner descartável da imagem do worker, sem rede, com 1,5 GB de memória e 2 CPUs. Todos usaram o **Tesseract 5.5.0 real**, com `por+eng`.

| Etapa (código da v2) | CASA `ee6c8055` | A `964bfd8d` / `1666b2b0` | CACTO papel `08c3275a` |
| --- | --- | --- | --- |
| `--psm 3` na imagem inteira (`reconhecer`) | **0 palavras brutas** | 0 palavras / lixo de confiança < 60 | 0 palavras |
| `--psm 3` no recorte do YOLO (`reconhecer` da região) | **0 palavras brutas** | 0 palavras | 0 palavras (4 regiões) |
| `localizar_linhas` (24 candidatas) | **nenhuma sobre a palavra** (todas no piso) | nenhuma sobre a letra | nenhuma sobre a palavra |
| Montagem `--psm 11` + `linha_plausivel` | `=`@66 (piso), descartado | — | lixo, descartado |
| Filtro de confiança (60) | nada a descartar | nada a descartar | nada a descartar |
| Banco e API | gravam fielmente `sem_texto` | idem (`nao_executado` em `1666b2b0`) | idem |

**Não houve hipótese bruta descartada.** O texto nunca chegou ao Tesseract num recorte que ele conseguisse ler. Limiar, mesclagem, persistência SQL e modelo público não são a causa.

### Fatos comprovados

1. **O localizador de linhas rejeita letras grandes manuscritas ou de fita.** O código está em [reconhecimento_texto.py:144-147](../services/analise-imagens/analise_imagens/reconhecimento_texto.py#L144-L147), inalterado desde a v2. Instrumentei os contornos sobre a palavra:
   - **CASA:** "CA" unidos formaram uma caixa com densidade de bordas **0,18 < 0,25**. "S" e "A" ficaram separados, porque o fechamento de 11 px é menor que o espaço entre letras manuscritas, e caíram em `w < 1,5·h`.
   - **A de fita:** densidade **0,03**, `w < 1,5·h` e `h > 20 %`. O gradiente 3×3 só marca a borda de um traço grosso.
   - **CACTO no papel:** a caixa da palavra inteira (635–1153 × 851–1106) foi rejeitada só pela densidade, **0,13**.

   Os limites foram calibrados para texto impresso pequeno, que tem bordas densas.
2. **Caractere isolado era rejeitado por projeto.** [`linha_plausivel`](../services/analise-imagens/analise_imagens/reconhecimento_texto.py#L115) exige uma palavra com 3 ou mais alfanuméricos. O localizador exige `w ≥ 1,5·h`.
3. **`--psm 3` é o modo que falha em recortes.** Com a palavra recortada, o mesmo binário lê **CASA com confiança 95–96** em PSM 6/7/8/11/13, e **A com 96–97** em PSM 6/7/8/10/13, sem nenhum pré-processamento (tabela no §3).
4. **O OCR dependia do YOLO.** Em `1666b2b0`, o vaso com a letra A não foi detectado, e o OCR ficou `nao_executado` (`processador_imagens.py`, `if deteccoes:` da v2).
5. O YOLO **não** bloqueou o caso CASA. Houve detecção `cup` com 0,3509 e o OCR foi executado. A configuração do YOLO não foi alterada.

### Hipótese não confirmada (CACTO no papel)

O CACTO a caneta sobre papel pautado tem contraste de 37 a 62 no canal máximo RGB e letras com traço duplo e fragmentado. Mesmo recortado à mão, o Tesseract lê no máximo `CACTI`@44 ou `CACO`@31. Na folha inteira com `--psm 11`, sai fragmentado: `CAC TO`@95. Atribuo a falha à qualidade do traço e à pauta, mas não há correção comprovada.

## 2. Antes × depois por imagem

"Real" é a fotografia original do banco, com SHA-256 conferido. "Sintética" e "fixture" estão indicadas como tal.

| Caso | Tipo | v2 (banco `agricultura`) | v3 global | v3 região | Observação |
| --- | --- | --- | --- | --- | --- |
| CASA manuscrita `ee6c8055` | real | `sem_texto` / `sem_texto` | **`CASA`** | **`CASA`** | YOLO idêntico: cup 0,3509 e a mesma caixa |
| Letra A de fita `964bfd8d` | real | `sem_texto` / `sem_texto` | **`A`** | **`A`** | PSM 10 = 92,5, PSM 8 = 95,2 |
| Letra A de fita `1666b2b0` | real, sem detecção | `nao_executado` (`sem_deteccao_relevante`) | **`A`** | — | OCR independente do YOLO |
| CACTO no papel `08c3275a` | real | `sem_texto` | `sem_texto` | `sem_texto` | **Limitação**: nenhum texto falso |
| CACTO na etiqueta `7b1aae92` | real | `CACTO` / região `sem_texto` | `CACTO` | **`CACTO`** | Preservado; agora aparece também na região |
| Logo UFRRJ `d511694e` | real, sem detecção | `nao_executado` | `UFRRJ / UNIVERSIDADE FEDERAL RURAL / DO RIO DE JANEIRO` | — | Ganho por independência do YOLO |
| Adesivo EY `31f9ffdd` | real | `sem_texto` | `sem_texto` | `sem_texto` | Texto de ~7 px continua fora do alcance |
| "P" pintado `478d92d4`, `5c2a42c4` | real | `sem_texto` / `nao_executado` | `sem_texto` | `sem_texto` | Limitação (PSM 10 lê `D`, PSM 8 lê `P`: discordam) |
| COCO 000000000139 | fixture | `sem_texto` | `sem_texto` | `sem_texto` | Controle negativo |
| "ESTUFA A / LOTE 12 VASOS" | fixture composta | `texto_encontrado` | idem | — | Regressão positiva preservada |
| Placa "ESTUFA A / LOTE 12 TOMATE" | fixture, sem detecção | (OCR direto) | idem, agora também no pipeline | — | Preservada |
| CASA e A em ½×, 2× e girados 8° | derivadas reais | — | `CASA` / `A` em todas | — | Estabilidade |
| Recortes de piso, parede, folhagem, rejunte, madeira e tapete como imagem inteira | derivadas reais | — | `sem_texto` em todos | — | Controles negativos |
| Recorte do teclado como imagem inteira | derivada real | — | símbolos (`= =`, `qu`, `3`) | — | Vem de `--psm 3` na imagem inteira, **comportamento pré-existente** (nenhuma candidata de glifo) |
| Cena sintética CASA + A | sintética (teste unitário) | — | `CASA`, `A` | — | `TestTesseractReal` |

## 3. Experimentos (Tesseract real)

Recortes focados marcados por inspeção visual, com 9 pré-processamentos: original, cinza, cinza com altura de 40 e de 64 px, Otsu h40, Otsu h64, Otsu h64 com margem branca, adaptativa h64 e invertida h64. A tabela completa por variante, com as colunas `imagem, regiao, psm, preprocessamento, texto_bruto, confianca, texto_aceito, duracao`, está em `.local/diagnosticos-ocr/tabela_experimentos.md`.

**Positivos:** variantes que leram o texto correto com confiança ≥ 60, sobre o total.

| Região | PSM 3 | PSM 6 | PSM 7 | PSM 8 | PSM 10 | PSM 11 | PSM 13 | Melhor confiança |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| CASA, recorte da palavra | 1/9 | 9/9 | 9/9 | 9/9 | — | 9/9 | 9/9 | 96,3 |
| CASA, recorte do YOLO | 0/9 | 1/9 | 0/9 | 0/9 | — | 9/9 | 0/9 | 95,9 |
| A de fita (964bfd8d), letra | 0/9 | 8/9 | 8/9 | 8/9 | 8/9 | 7/9 | 8/9 | 96,9 |
| A de fita (1666b2b0), letra | 2/9 | 8/9 | 8/9 | 8/9 | 8/9 | 8/9 | 8/9 | 96,8 |
| CACTO no papel, palavra | 0/9 | 0/9 | 0/9 | 0/9 | — | 0/9 | 0/9 | `CACTI`@44 |
| CACTO na etiqueta | 0/9 | 8/9 | 8/9 | 7/9 | — | 0/9 | 2/9 | 92,8 |

O pré-processamento quase não alterou CASA nem A. A alavanca é **recortar o texto**, não binarizar.

**Negativos:** variantes com alguma palavra aceita nos limiares 40 / 50 / 60, de 9.

| Textura | PSM 6 | PSM 7 | PSM 8 | PSM 10 | PSM 11 | Maior confiança de lixo |
| --- | --- | --- | --- | --- | --- | --- |
| Piso | 9 / 5 / 4 | 0 / 0 / 0 | 7 / 0 / 0 | 6 / 0 / 0 | 9 / 8 / 6 | 93,4 |
| Parede xadrez | 7 / 5 / 5 | 3 / 1 / 1 | 6 / 2 / 2 | 6 / 2 / 2 | 6 / 5 / 1 | 83,0 |
| Folhagem | 7 / 7 / 3 | 5 / 5 / 2 | 7 / 6 / 1 | 7 / 6 / 1 | 6 / 6 / 1 | 75,8 |
| Piso com rejunte | 7 / 6 / 6 | 0 / 0 / 0 | 1 / 0 / 0 | 1 / 0 / 0 | 9 / 9 / 7 | 90,0 |
| Madeira | 2 / 1 / 1 | 0 / 0 / 0 | 2 / 1 / 1 | 2 / 1 / 1 | 7 / 6 / 6 | 84,2 |
| Tapete com respingos | 9 / 9 / 9 | 0 / 0 / 0 | 4 / 1 / 0 | 3 / 1 / 0 | 9 / 9 / 8 | 92,9 |

Conclusões:

- **Baixar o limiar não resolve nada e piora os falsos positivos.** Não havia palavra a recuperar, e cada redução para 50 ou 40 multiplica o lixo aceito. O limiar continua **60**.
- PSM 6 e 11 sobre textura produzem lixo com confiança de até 93. Por isso não são usados nas candidatas novas.
- PSM 7, 8 e 10 sobre textura geram lixo de baixa confiança, com exceção de letras soltas como `a`@71 e `E,`@68. Por isso o caractere isolado exige concordância entre PSM 10 e PSM 8, maiúscula ou dígito e confiança ≥ 85.

**Protótipo do localizador de glifos.** A leitura do **recorte** da letra A saía `A,`@80. A leitura da **máscara** dos componentes saiu `A`@92,5/95,2. Duas regras nasceram de falsos positivos medidos:

- **Glifo isolado:** um `A` com confiança 94,6 e PSM 10 e 8 concordantes apareceu numa **mancha de sol no piso** (`7b1aae92`). O componente encostava na borda e tinha ruído de fundo de 22,5, contra 5–15 nas letras reais. Daí as regras de borda e de ruído ≤ 18.
- **Isolamento:** o `T` real do CACTO, lido sozinho, seria uma leitura parcial (`T`@88/90). As letras vizinhas existiam, só que com contraste baixo. Daí a regra de que o glifo isolado não pode ter forma de letra vizinha.

## 4. Arquivos modificados nesta etapa

Todos os nomes próprios novos estão em português: `localizar_glifos`, `vizinhos`, `CandidataGlifos`, `reconhecer_caractere`, `reconhecer_candidata`, `palavras`, `incorporar_trechos`, `ocr_sem_deteccao` e `OCR_SEM_DETECCAO`.

| Arquivo | Motivo |
| --- | --- |
| [reconhecimento_texto.py](../services/analise-imagens/analise_imagens/reconhecimento_texto.py) | `localizar_glifos` e `vizinhos` (L157–236); `reconhecer_caractere`, `reconhecer_candidata` e `palavras` (L354–381); `reconhecer_cena` passa a ler as candidatas de glifos e devolve `trechos` com caixa (L383); `contido` trata trechos curtos como palavra inteira (L278); `ResultadoOcr.trechos`, campo opcional, não persistido |
| [processador_imagens.py](../services/analise-imagens/analise_imagens/processador_imagens.py) | `ocr_sem_deteccao` (L142) e `incorporar_trechos` (L105), que atribuem à região o texto localizado dentro da caixa |
| [configuracao.py](../services/analise-imagens/analise_imagens/configuracao.py) | `OCR_SEM_DETECCAO` (`0`/`1`, padrão `1`) e versão padrão `…-v3` |
| [main.py](../services/analise-imagens/analise_imagens/main.py) | Repassa `ocr_sem_deteccao`; `--prova-real` informa a versão e a opção |
| [docker-compose.yml](../docker-compose.yml) | Âncora de versão `…-v3`; `OCR_SEM_DETECCAO` no worker |
| [repositorio_fotografias.py](../services/auth-api/auth_service/repositorio_fotografias.py) | Versão padrão da API `…-v3` (consistência verificada por teste) |
| [consulta_analises.py](../services/auth-api/auth_service/consulta_analises.py) | Só o comentário do invariante de `motivo_ocr`; o contrato não mudou |
| Testes: [test_reconhecimento_texto.py](../services/analise-imagens/tests/test_reconhecimento_texto.py), [test_processador_imagens.py](../services/analise-imagens/tests/test_processador_imagens.py), [test_leitor_e_configuracao.py](../services/analise-imagens/tests/test_leitor_e_configuracao.py) | Ver §6 |
| Docs: [analise_imagens.md](analise_imagens.md), [contratos.md](contratos.md), este relatório | Documentação existente atualizada |

Não houve alteração de schema nem migração. `motivo_ocr` continua derivado e o modelo público da API é o mesmo. O YOLO não mudou: modelo, classes, limiar 0,35 e coordenadas são os mesmos. Nenhuma dependência nova foi adicionada; OpenCV, NumPy e Pillow já estavam fixados.

## 5. Fluxo final

```text
original (SeaweedFS, reader, SHA-256 conferido) → EXIF → imagem em pé
  ├─ YOLOv8s (inalterado) → detecções cup/vase/potted plant
  └─ OCR da imagem inteira (com detecção, ou sempre se OCR_SEM_DETECCAO=1)
       1. --psm 3 na imagem (lado ≤ 1600 px)                     → texto base
       2. localizar_linhas (gradiente) → montagem → 1× --psm 11   → linhas plausíveis (3+ alfanum ≥ 60)
       3. localizar_glifos (máximo RGB → limiar adaptativo → componentes de tinta;
          geometria de letra, contraste ≥ 60, fundo uniforme, fora da borda; vizinhos → palavra)
          ≤ 4 candidatas, lidas pela MÁSCARA (tinta preta sobre branco):
            palavra  → --psm 7 → mesma plausibilidade das linhas
            1 glifo  → só se grande, de fundo muito uniforme e sem vizinhos;
                       --psm 10 e --psm 8 devem concordar (A–Z/0–9, conf ≥ 85)
       texto = base + trechos novos (sem repetir); trechos guardam a caixa
  └─ cada região (≤ MAXIMO_REGIOES_OCR): --psm 3 no recorte + trechos com centro dentro da caixa
→ PostgreSQL (mesmas colunas: estado_ocr/texto_ocr global e por detecção; UNIQUE(foto_id, versao_pipeline))
→ API GET /api/fotografias/{id}/analise (inalterada)
```

Relação com o YOLO: detectar objetos e localizar texto são tarefas diferentes. O YOLO decide as **regiões** persistidas. O texto é localizado pelo OCR e só depois atribuído à região que o contém. Falha em qualquer chamada do Tesseract resulta em `erro`, com nova tentativa pelo worker, e nunca em texto parcial.

## 6. Testes executados

| Execução | Comando | Resultado | Natureza |
| --- | --- | --- | --- |
| Suíte do worker **na imagem do worker** | `docker run … sistemasdistribuidos-iot-analise-imagens python -B -m unittest discover -s tests` | **60 OK, 0 pulados** | Inclui o localizador OpenCV real e `TestTesseractReal` (**binário real**) |
| Runner oficial de todas as suítes | `docker compose --profile tools run --rm --no-deps infra-validation` | raiz 24 testes (**1 erro pré-existente**, ver abaixo); auth-api **96 OK**; camera-producer **8 OK**; analise-imagens **60 OK** (5 pulados: OpenCV/Tesseract ausentes nessa imagem) | Tesseract simulado |
| Integração + worker real + API | `python -B scripts/validar_analises.py` | **13/13 OK**; o worker real v3 processou 9 fotos no banco isolado `teste_analises_b98f…` (prefixo `testes/52c12bb9…/`); verificação pela API com sucesso; `--verificar`, `--prova-real` e `--ocr-direto` com saída 0 | **Inferência real** (YOLO + Tesseract) com PostgreSQL e SeaweedFS reais |
| Pipeline completo nas 9 fotos reais e 3 fixtures | `--prova-real` em contêiner descartável | Tabela do §2 | **Inferência real** |
| Estresse (texturas e escalas) | `avaliar_cena.py` (local) | §2 | **Tesseract real** |
| `docker compose config --quiet`, `git diff --check` | — | OK | — |

Na API do banco isolado, `casa_manuscrita.jpg` voltou como `texto_encontrado` / `CASA`, tanto global quanto na detecção `cup` 0,3509. `letra_a_fita.jpg` voltou `A` / `A`, e `letra_a_fita_sem_deteccao.jpg` voltou `A`. As cópias das fotos reais usadas nessa validação estão em `.local/amostras-analise/`, pasta ignorada.

Testes novos ou ampliados:

- **Simulados, com valores medidos nas fotos reais:**
  - CASA com PSM 3 vazio e lido na candidata;
  - palavra curta ou de baixa confiança descartada;
  - caractere com PSM 10 e 8 concordantes, inclusive `A,` → `A`;
  - descartes por discordância (`D` × `P`), confiança 80,5 (sem segunda chamada), minúscula, símbolo, várias palavras ou nenhuma hipótese;
  - falha numa candidata resulta em `erro`;
  - `A` isolado não "contido" em `CASA`;
  - TSV com `conf=-1` e vários blocos (filtro em 60 × 40);
  - OCR sem detecção, configurável, que executa e não inventa texto;
  - texto da candidata atribuído só à região que o contém;
  - preservação de `erro` e do texto próprio da região;
  - erro na cena não quebra as regiões;
  - `OCR_SEM_DETECCAO` padrão, desligável e com valor inválido recusado.
- **OpenCV real:**
  - palavra de traço fino e letra de traço grosso localizadas;
  - ruído, fundo liso e forma cortada pela borda sem candidatas;
  - letra legível de palavra maior não vira caractere isolado.
- **Tesseract real:** cena sintética com CASA e A reconhecidos; imagem lisa → `sem_texto`.

**Erro pré-existente, sem relação com o OCR.** `test_api_e_worker_usam_a_mesma_versao_de_pipeline`, criado na Etapa 6.1 e ainda não commitado, lê `docker-compose.yml`, mas `infra/validation/Dockerfile` não copia esse arquivo para a imagem. Por isso falha nesse contêiner com `FileNotFoundError`. No host, com os valores v3, o teste **passa**. A correção mínima seria uma linha `COPY docker-compose.yml ./` no Dockerfile de validação. Não a fiz, por estar fora do escopo.

**Segurança verificada:**

- O código novo não faz log nem `print`.
- Os logs do worker em execução não contêm texto OCR.
- `test_11_privilegios_minimos_do_worker_e_da_api` passou: o worker continua só com `reader` e `metadata_worker`.
- O diff não contém segredos.
- Os 9 originais continuam com o SHA-256 conferido, e nenhuma fotografia foi alterada no SeaweedFS.

## 7. Versão do pipeline e reprocessamento

A semântica do OCR mudou. Por isso o padrão passou a `yolov8s-coco-tesseract-v3`, e a v2 **não** foi sobrescrita (`UNIQUE(foto_id, versao_pipeline)`).

**Estado atual.** As imagens Docker `analise-imagens` e `validacao-analises` foram reconstruídas, mas o worker e a API **em execução não foram recriados**. Eles continuam na v2, sobre o banco `agricultura`, que segue só com resultados v1 (6) e v2 (9) e nenhuma tarefa v3. Tarefas concluídas da v2 nunca são sobrescritas.

### Procedimento seguro de reprocessamento

1. **Somente as fotos escolhidas, sem tocar no banco principal (recomendado e já executado).** Copie os originais escolhidos para `.local/amostras-analise/`, pasta ignorada, e rode `python -B scripts/validar_analises.py`. As fotos são enviadas para um banco isolado e um prefixo `testes/<uuid>/` novos. O worker real v3 as processa, a API confere o resultado, e nada é apagado.
2. **Banco principal.** Ao recriar a API e o worker juntos (`docker compose --profile infra-v2 up -d --build --wait auth-api analise-imagens`), a reconciliação cria uma tarefa v3 para **cada** foto armazenada, hoje 9, todas de teste. Os resultados v1 e v2 ficam intactos e consultáveis com `VERSAO_PIPELINE_ANALISE=yolov8s-coco-tesseract-v2` na API. O código atual **não** permite limitar a reconciliação a fotos escolhidas. Isso exigiria uma opção aditiva no worker (por exemplo `RECONCILIAR_TAREFAS=0`) e a inserção manual das tarefas escolhidas. Fica como próximo passo, se você desejar. Não executei esse passo nem disparei nenhum reprocessamento no banco principal.

API e worker devem ser recriados **juntos**. Com versões diferentes, a API consulta uma versão que o worker não produz.

## 8. Limitações, custo e privacidade

- **Não resolvido:**
  - CACTO a caneta em papel pautado: o Tesseract lê no máximo `CACTI`@44 mesmo com recorte ideal;
  - "P" pintado nas fotos de 12 MP: PSM 10 e PSM 8 discordam;
  - texto impresso muito pequeno, como o adesivo EY de cerca de 7 px.

  Em todos esses casos o resultado é `sem_texto`, não um texto falso.
- **Pré-existente:** `--psm 3` na imagem inteira pode aceitar símbolos soltos em cenas muito texturizadas, como o teclado do §2. Esse comportamento é o mesmo da v1/v2 e não foi alterado.
- **Regras calibradas em amostra pequena:** 9 fotos reais e 14 recortes ou variações. Novos falsos positivos de caractere isolado são possíveis. As regras de concordância, borda, ruído, tamanho e isolamento limitam o risco, mas não o eliminam.
- **Custo de CPU:**
  - +1 a 4 chamadas curtas ao Tesseract, com 0,3 a 0,5 s cada;
  - localização de glifos de 0,1 a 0,9 s (12 MP);
  - OCR também em fotos sem detecção, de 1 a 4 s.

  Medidas na v3: de 1,2 a 11 s por foto, incluindo o YOLO. As durações da v2 no banco variavam de 2,7 a 35,8 s. O tempo limite por chamada continua em 20 s, e todo o processamento continua no worker, fora do upload.
- **Privacidade:**
  - textos e fotos só em `.local/`;
  - o worker continua sem internet e sem logar texto;
  - em `docs/` entram apenas os rótulos de teste já conhecidos (CASA, A, CACTO) e contagens.
- **Próximos passos mínimos:**
  1. decidir quando recriar a API e o worker na v3;
  2. corrigir o `COPY docker-compose.yml` do validador;
  3. opcionalmente, criar a opção de reconciliação seletiva;
  4. ampliar os controles negativos com mais fotos reais.

## 9. Estado final do Git

Sem commit, push, pull, merge, rebase, reset, stash ou clean. Saída de `git status --short` ao final:

```text
 M docker-compose.yml
 M docs/analise_imagens.md
 M docs/contratos.md
 M infra/validation/test_integracao_analises.py
 M services/analise-imagens/analise_imagens/configuracao.py
 M services/analise-imagens/analise_imagens/main.py
 M services/analise-imagens/analise_imagens/processador_imagens.py
 M services/analise-imagens/analise_imagens/reconhecimento_texto.py
 M services/analise-imagens/requirements.txt
 M services/analise-imagens/tests/test_leitor_e_configuracao.py
 M services/analise-imagens/tests/test_processador_imagens.py
 M services/analise-imagens/tests/test_reconhecimento_texto.py
 M services/auth-api/auth_service/consulta_analises.py
 M services/auth-api/auth_service/repositorio_fotografias.py
 M services/auth-api/tests/test_consulta_analises.py
 M tests/test_configuracao_infraestrutura.py
?? docker-compose.override.yml
?? docs/relatorio_diagnostico_ocr.md
(registro histórico de investigação anterior, não constitui estado atual)
```

`docker-compose.override.yml` é um arquivo do usuário, não rastreado. Ele já existia e não foi alterado. As mudanças em `infra/validation/test_integracao_analises.py`, `requirements.txt`, `test_consulta_analises.py` e `tests/test_configuracao_infraestrutura.py` são da Etapa 6.1 e não foram tocadas nesta etapa.
