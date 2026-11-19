# Etapa 6: análise de imagens com YOLOv8 e Tesseract

> Relatório de execução. O contrato e a operação estão em [análise de imagens](analise_imagens.md). Este documento registra o que foi verificado, alterado e executado, com resultados reais. Testes com modelos simulados aparecem separados da inferência real.

Data: 19/11/2026 (America/Sao_Paulo). Repositório: <https://github.com/pedromota07/SistemasDistribuidos-IoT.git>.

## 1. Escopo, preservação e segurança prévia

Objetivo: processar de forma automática e assíncrona as fotografias já armazenadas no SeaweedFS, com YOLOv8 (detecção) e Tesseract (OCR), usando tarefas e resultados persistidos no PostgreSQL e uma rota autenticada de consulta.

Fora do escopo, **não implementado**: consulta integrada por período com sensores, interface visual, Nginx, GPU e treinamento de modelos.

### 1.1 Preservação do trabalho acumulado

- Branch `feat/etapa-02-arquitetura-infra`, HEAD `608ef26` (igual a `origin/main`), com 14 arquivos versionados modificados e 50 não rastreados das Etapas 2–5 antes desta etapa.
- O checkpoint anterior (`.local/checkpoint-antes-fotografias-20261119T010808/`) foi conferido por `sha256sum -c` (3/3 OK) e **não** foi restaurado.
- Ponto de recuperação adicional **fora do repositório e fora de `.local/`**:

```text
../SistemasDistribuidos-IoT-recuperacao/antes-analise-imagens-20261119T014625/
  HEAD.txt                        f54d957b…187d
  alteracoes_versionadas.patch    f9bb5a24…637e
  nao_rastreados.tar              e572b925…584b   (0 arquivos .env/.secrets — conferido)
  hashes_nao_rastreados.txt       a7f57a92…314a   (SHA-256 de cada arquivo)
  hashes_versionados_atuais.txt   e544500c…ca02
  SHA256SUMS
```

- `.env` e `.secrets/` não foram copiados. Se você quiser poder recuperar os segredos, guarde uma cópia num local privado e fora da pasta sincronizada (por exemplo, um gerenciador de senhas). Sem esses arquivos, os volumes atuais do banco e do S3 ficam inacessíveis.
- Não houve commit, push, merge, reset, clean, stash, checkout forçado, `down -v` nem `--remove-orphans`.

**Commits recomendados** (não executados; dependem de decisão sua), pequenos e revisáveis:
1. Etapa 2: infraestrutura `infra-v2` (PostgreSQL, SeaweedFS, validação).
2. Etapa 3: autenticação humana.
3. Etapa 4: consulta de sensores.
4. Etapa 5: fotografias e EXIF.
5. Etapa 6: migração 004 e enfileiramento atômico na API.
6. Etapa 6: serviço `analise-imagens` e testes.
7. Etapa 6: documentação.

### 1.2 Política de exclusão no SeaweedFS (pendência de segurança)

| Verificação | Resultado |
| --- | --- |
| Binário SeaweedFS 4.54 (mesmo digest do Compose) | Contém ações de política S3 (`s3:DeleteObject`) e suporte a política de bucket |
| Teste em **instância descartável** (`scripts/testar_politica_exclusao_s3.py`: mesma imagem, tmpfs, rede interna própria, credenciais aleatórias, removida ao fim) | Sem política: escritor exclui (204) e o objeto some. Com `Deny s3:DeleteObject`: `DeleteObject` → **403** (chave existente e inexistente), `DeleteObjects` → 200 mas o **objeto permanece**, PUT condicional (200/412) e GET do leitor intactos |
| Aplicação no bucket real `fotos-dev` | **Não executada: bloqueada pelo sistema de permissões desta sessão.** Script pronto e reversível: `infra/validation/politica_bucket_fotografias.py` |

Conclusão: o SeaweedFS 4.54 **consegue** negar exclusão. No bucket real, a identidade `uploader` **continua podendo excluir** até a aplicação ser autorizada. A ressalva continua: não expor a aplicação publicamente. Mitigações já ativas:
- o worker não recebe a identidade de escrita e recusa iniciar se ela estiver montada;
- a API não chama `DeleteObject`, e um teste confere isso.

Comando para aplicar quando você autorizar. Usa a identidade `bootstrap`, recusa sobrescrever uma política diferente e faz a sonda de exclusão só numa chave inexistente:

```powershell
docker compose --profile tools run --rm --no-deps `
  -v "${PWD}/infra/validation/politica_bucket_fotografias.py:/workspace/infra/validation/politica_bucket_fotografias.py:ro" `
  infra-validation python -B infra/validation/politica_bucket_fotografias.py aplicar
```

### 1.3 Operações com efeito realizadas

| Operação | Efeito |
| --- | --- |
| `scripts/inicializar_ambiente_local.py` | Acrescentou `METADATA_WORKER_PASSWORD` ao `.env` e criou `.secrets/metadata-worker-password`; nada sobrescrito |
| Builds | Imagens `analise-imagens` (2,74 GB), `infra-validation`, `validacao-analises`, `validacao-fotografias`, `validacao-usuarios`, `migracao-usuarios`, `auth-api` |
| Instância SeaweedFS descartável | Criada e removida (contêiner `--rm` e rede própria) |
| `migracao-usuarios` na base de uso `agricultura` | Migração **004** aplicada; papel `metadata_worker` criado com senha do secret |
| `validar_analises.py` (3 execuções) | 3 bancos `teste_analises_*` e objetos em `fotos-dev/testes/<uuid>/` (mantidos) |
| `validar_fotografias.py`, `validar_autenticacao.py` | Bancos de prova novos (mantidos) |
| `docker compose --profile infra-v2 up -d --no-deps` | `auth-api` recriado; `analise-imagens` iniciado |

### 1.4 Incidente: queda do Docker Desktop

Às 02:14:39, durante a regressão, o motor Docker caiu (`error waiting for container: unexpected EOF`). O Docker Desktop reiniciou sozinho às 02:15:04. Os três serviços voltaram pela política `unless-stopped`, e os volumes `metadata_v2_data` e `seaweedfs_v2_data` ficaram intactos. Os resultados reais gravados antes da queda foram reconferidos depois dela (`sucesso: true`, seção 6.4).

Causa provável, não comprovada: pressão de memória na VM do Docker, por builds grandes (PyTorch) seguidos de execuções em sequência. Todas as regressões foram executadas de novo após a queda.

## 2. Arquivos criados e alterados

| Arquivo | Situação | Motivo |
| --- | --- | --- |
| `infra/postgres/migracoes/004_criar_analises.sql` | Novo | Tarefas, resultados, detecções, gatilhos, papel `metadata_worker`, privilégios mínimos |
| `services/auth-api/auth_service/repositorio_fotografias.py` | Alterado | `marcar_armazenada()` insere a tarefa na mesma transação; `versao_pipeline_configurada()` |
| `services/auth-api/auth_service/consulta_analises.py` | Novo | Leitura e modelo público da análise |
| `services/auth-api/auth_service/main.py` | Alterado | Rota `GET /api/fotografias/{foto_id}/analise` |
| `services/auth-api/auth_service/migracoes.py` | Alterado | `definir_senha_worker()` a partir do secret, com literal escapado e sem registro do comando |
| `services/auth-api/tests/test_consulta_analises.py` | Novo | 4 testes da rota |
| `services/analise-imagens/` (Dockerfile, requirements, `.dockerignore`) | Novo | Serviço isolado: Python 3.11, Torch CPU, Tesseract, pesos conferidos |
| `services/analise-imagens/analise_imagens/*.py` | Novo | `configuracao`, `falhas`, `leitor_fotografias`, `deteccao_objetos`, `reconhecimento_texto`, `processador_imagens`, `repositorio_analises`, `tarefas_analise`, `main` |
| `services/analise-imagens/tests/*.py` | Novo | 36 testes unitários (simulados) |
| `infra/validation/test_integracao_analises.py` | Novo | 12 testes de integração + modo `verificar` |
| `infra/validation/test_integracao_fotografias.py` | Alterado | Expectativa de migrações aceita a 004 |
| `infra/validation/Dockerfile` | Alterado | Copia o novo teste |
| `infra/validation/sonda_politica_exclusao.py`, `politica_bucket_fotografias.py` | Novos | Teste descartável e aplicação da política de exclusão |
| `scripts/testar_politica_exclusao_s3.py`, `scripts/validar_analises.py` | Novos | Orquestradores |
| `scripts/inicializar_ambiente_local.py` | Alterado | Secret do worker |
| `scripts/executar_testes_unitarios.py` | Alterado | Inclui a suíte do worker |
| `docker-compose.yml` | Alterado | Serviço `analise-imagens`, `validacao-analises`, secret do worker, `VERSAO_PIPELINE_ANALISE` na API |
| `docs/analise_imagens.md`, `docs/relatorio_analise_imagens.md` | Novos | Documentação e relatório |
| `docs/contratos.md`, `docs/arquitetura_alvo.md`, `docs/fotografias.md`, `README.md` | Alterados | Etapa 6 implementada |

## 3. Arquitetura real

```mermaid
flowchart LR
    subgraph sincrono [Síncrono: requisição HTTP]
      AD[Administrador] -->|POST /api/fotografias| API[auth-api]
      API -->|1 INSERT reservado| PG[(PostgreSQL)]
      API -->|2 PUT condicional - uploader| S3[(SeaweedFS)]
      API -->|3 TRANSAÇÃO: armazenado + tarefa| PG
      API -->|201 sem esperar IA| AD
      CL[Cliente/Admin] -->|GET /analise| API -->|SELECT| PG
    end
    subgraph assincrono [Assíncrono: worker independente]
      W[analise-imagens] -->|reclamar: SKIP LOCKED + reserva| PG
      W -->|GET + SHA-256 - reader| S3
      W --> YOLO[YOLOv8s CPU] --> OCR[Tesseract]
      W -->|TRANSAÇÃO: resultado + detecções + concluido| PG
    end
```

As duas metades só se comunicam pelo PostgreSQL, que funciona como fila durável. Não foi introduzido Redis, Celery nem outro broker: a tabela com `FOR UPDATE SKIP LOCKED` atende ao volume do projeto e já é transacional junto com a confirmação da foto. Um broker separado reabriria o problema que esta etapa resolve: como registrar "foto armazenada" e "tarefa criada" atomicamente em dois sistemas diferentes.

## 4. Modelo SQL, reserva, retentativas e transações

### 4.1 Enfileiramento atômico (API)

```python
# services/auth-api/auth_service/repositorio_fotografias.py: marcar_armazenada()
with self.conexao() as conexao:          # COMMIT no fim; ROLLBACK se algo falhar
    conexao.execute("UPDATE app.fotografias SET estado_armazenamento='armazenado' ... ")
    conexao.execute("INSERT INTO app.tarefas_analise(foto_id, versao_pipeline) "
                    "SELECT foto_id, %s FROM app.fotografias WHERE foto_id=%s AND estado_armazenamento='armazenado' "
                    "ON CONFLICT (foto_id, versao_pipeline) DO NOTHING", ...)
```

Se o INSERT falha, o UPDATE também é desfeito. A foto continua `reservado` e a resposta é 503 `registro_pendente`; a retomada com a mesma `Idempotency-Key` ou a reconciliação da Etapa 5 conclui as duas coisas juntas. Comprovado em `test_03`, com privilégio revogado de propósito no banco isolado.

### 4.2 Reclamação concorrente com reserva

```sql
WITH candidata AS (
  SELECT tarefa_id FROM app.tarefas_analise
  WHERE versao_pipeline=$v AND tentativas < maximo_tentativas AND (
        (estado='pendente' AND proxima_execucao <= now())
     OR (estado='processando' AND reserva_expira_em < now()))      -- worker que caiu
  ORDER BY proxima_execucao, criado_em LIMIT 1 FOR UPDATE SKIP LOCKED)
UPDATE app.tarefas_analise t SET estado='processando', tentativas=t.tentativas+1,
       dono_reserva=$dono, reserva_expira_em=now()+make_interval(secs=>$reserva), iniciado_em=now()
FROM candidata WHERE t.tarefa_id=candidata.tarefa_id RETURNING t.*;
```

`SKIP LOCKED` faz cada worker pular as linhas já travadas por outro. A conclusão só grava se `dono_reserva` ainda for o próprio worker (`UPDATE ... WHERE dono_reserva=$dono`); caso contrário, faz rollback e não insere resultado.

### 4.3 Retentativas e falhas

| Tipo | Exemplos | Efeito |
| --- | --- | --- |
| Transitória | S3 indisponível, falha de inferência, memória, OCR com erro | `pendente` com `proxima_execucao = now() + 30·2^(n−1)` s (máx. 900) |
| Permanente | `objeto_ausente`, `objeto_divergente`, `imagem_invalida`, `fotografia_nao_armazenada` | `erro` imediato |
| Esgotada | Tentativas ≥ máximo (padrão 3) | `erro` com o último código |
| Reserva vencida sem tentativas | Worker caiu repetidamente | `erro`/`reserva_expirada` |

### 4.4 Idempotência e consistência

- `UNIQUE(foto_id, versao_pipeline)` em tarefas e resultados; `ON CONFLICT DO NOTHING`.
- Uma tarefa concluída é imutável (gatilho `proteger_tarefa_analise`).
- `app.fotografias.estado_analise` é sincronizado pelo gatilho `sincronizar_estado_analise` (SECURITY DEFINER, `search_path` fixo) na mesma transação de cada mudança de estado da tarefa.
- Semântica: **ao menos uma vez** na execução física, **efeito lógico único** no banco. Não se afirma "exatamente uma vez".

### 4.5 Privilégios

| Conta | Pode | Não pode |
| --- | --- | --- |
| `metadata_app` (API) | `INSERT(foto_id, versao_pipeline)` em tarefas; `SELECT` em tarefas, resultados e detecções | Alterar tarefas, gravar resultados, `UPDATE estado_analise` |
| `metadata_worker` | `SELECT` em colunas técnicas da foto; `SELECT`/`INSERT(chave)` e `UPDATE` das colunas de reserva em tarefas; `INSERT` em resultados e detecções | Ler `app.usuarios`, `usuario_id` ou horários EXIF; `DELETE`; DDL; superusuário |

## 5. Explicação didática

**YOLOv8.** Rede neural de detecção de objetos treinada no conjunto COCO (80 classes do cotidiano). Numa única passada pela imagem redimensionada para 640 px, ela propõe caixas, atribui a cada uma uma classe e uma confiança entre 0 e 1, e elimina caixas sobrepostas. Usamos o modelo **pré-treinado** `yolov8s` (“small”, 11 M parâmetros), sem treinar nada. Das 80 classes, interessam `cup` (copo), `vase` (vaso) e `potted plant` (planta em vaso). Exemplo real persistido: `potted plant 0.6511, caixa (230.0, 176.0)–(267.5, 213.0)`.

**Tesseract.** Motor de OCR: localiza linhas de texto e reconhece caracteres com um modelo LSTM por idioma (`por` e `eng` instalados). Ele não sabe o que é um vaso; só tenta ler letras. Por isso só é acionado quando o YOLO encontra um objeto de interesse: assim se procura texto onde faz sentido, como etiquetas de lote, e se economiza CPU. Sem texto legível, o resultado é `sem_texto`, não um erro, e nada é inventado.

**Por que o processamento é independente do upload.** A inferência em CPU levou de 0,2 s a 7,4 s por foto nas provas, e pode falhar ou exigir memória. Se a requisição de upload esperasse, ela ficaria lenta e frágil, e uma queda do processo de IA perderia o trabalho. Com uma fila durável:
- o upload responde assim que a foto e a tarefa estão gravadas;
- o worker pode estar parado, lento ou replicado;
- se ele cair, a reserva expira e outro retoma.

É o desacoplamento produtor/consumidor de Sistemas Distribuídos, com o PostgreSQL garantindo atomicidade e durabilidade.

## 6. Versões, ambiente e resultados reais

### 6.1 Versões e artefatos

| Item | Valor |
| --- | --- |
| Base | `python:3.11-slim@sha256:07d48…` (Debian 13.7) |
| PyTorch / torchvision | `2.5.1+cpu` / `0.20.1+cpu` (índice CPU oficial); `torch.cuda.is_available() = False` |
| Ultralytics | `8.3.40` (AGPL-3.0) |
| NumPy / OpenCV / Pillow | `2.4.6` / `5.1.0.95` / `12.0.0` |
| Pesos | `yolov8s.pt` de `ultralytics/assets` v8.2.0, SHA-256 `1f47a78bf100391c2a140b7ac73a1caae18c32779be7d310658112f7ac9aa78a` (conferido no build e na partida) |
| Tesseract | `5.5.0-1+b1`; dados `tesseract-ocr-por`/`-eng` `4.1.0-2` |
| Parâmetros | Limiar YOLO 0,35; inferência 640; limiar OCR 60; OCR `--psm 3`, `por+eng` |
| Recursos | `mem_limit 2g`, `cpus 2`, 2 threads de inferência, 1 thread por Tesseract; uso ocioso medido: 362 MiB |
| Rede | Somente `infra-v2-net` (interna); conexão a `github.com` falha (DNS) |

### 6.2 Testes com modelos SIMULADOS (unitários)

`docker compose --profile tools run --rm --no-deps infra-validation`:

| Suíte | Testes | Resultado |
| --- | --- | --- |
| Raiz | 23 | OK |
| `services/auth-api` | 94 (90 anteriores + 4 da rota de análise) | OK |
| `services/camera-producer` | 8 | OK |
| `services/analise-imagens` | 36 (YOLO, Tesseract e repositório simulados) | OK |
| **Total** | **161** | **OK** (linha de base anterior: 121) |

### 6.3 Integração (PostgreSQL e SeaweedFS reais, detector e OCR simulados)

`validacao-analises`, 12/12 OK na execução final (banco `teste_analises_ec229ed545444e9eb431052af9d10d11`, prefixo `testes/e53212c2998047b9a3ba0e253318b202/originais`):

| Teste | Comprova |
| --- | --- |
| `test_01` | Migrações `{2,3,4}` aplicadas uma vez; reexecução não altera nada |
| `test_02` | Upload real gera foto `armazenado` + tarefa `pendente` |
| `test_03` | INSERT da tarefa falha → UPDATE desfeito (foto `reservado`, sem tarefa); retomada idempotente enfileira |
| `test_04` | Backfill cria tarefa só para `armazenado`; segunda execução cria 0 |
| `test_05` | 2 workers simultâneos, 8 tarefas: 4 + 4, sem interseção |
| `test_06` | Reserva válida bloqueia o 2º worker; reserva vencida → retomada (tentativa 2); worker antigo não grava |
| `test_07` | Objeto ausente → `erro` na 1ª tentativa; transitória → `pendente`, depois `erro` com 2 tentativas; reserva esgotada → `erro`/`reserva_expirada` e foto `erro` |
| `test_08` | Reentrega não duplica resultado nem detecção; tarefa concluída imutável |
| `test_09` | Objeto ausente/adulterado → `objeto_ausente`/`objeto_divergente`; original continua legível |
| `test_10` | Ponta a ponta (simulado): API mostra `pendente` → `concluido`; sem campos internos; 401; 404 |
| `test_11` | Worker sem acesso a usuários/EXIF/DELETE/DDL; API sem alterar tarefas; GET anônimo no S3 = 403 |
| `test_12` | Envia as amostras reais e deixa as tarefas pendentes para o worker real |

Regressões após a queda do Docker: `validar_fotografias.py` **9/9 OK**; `validar_autenticacao.py` **9/9 OK** (inclui consulta de sensores); **30 testes de integração** no total.

### 6.4 Inferência REAL (YOLOv8 + Tesseract no contêiner do worker)

**Ponta a ponta real:** o worker `analise-imagens --uma-vez` rodou contra o banco isolado (`processadas: 3`), e a API leu os resultados persistidos:

| Amostra | YOLOv8 real | OCR real | Duração |
| --- | --- | --- | --- |
| `coco_000000000139.jpg` (cena COCO real) | `potted plant` 0.6511 e 0.3993; `vase` 0.4723 e 0.3596 | Imagem e 4 regiões: `sem_texto` (não há texto legível) | 5,6 s |
| `composta_cena_etiqueta.png` (cena + etiqueta) | `potted plant` 0.557 e 0.3952; `vase` 0.3682 | Imagem: **`ESTUFA A\nLOTE 12 VASOS`** (exato); regiões: `sem_texto` | 3,5 s |
| `placa_texto.png` (só texto, sem objeto) | 0 detecções relevantes | `nao_executado` (regra: OCR só com detecção) | 0,26 s |

**Provas diretas** (`--prova-real`, `--ocr-direto`, `--verificar`):
- `bus.jpg`, do pacote Ultralytics (pessoas e ônibus): 0 detecções relevantes, `concluido` com lista vazia.
- Tesseract direto na placa: **`ESTUFA A\nLOTE 12 TOMATE`**, exato.
- `--verificar`: SHA-256 dos pesos confere, Tesseract 5.5.0, `por+eng`, segredos proibidos ausentes.

Observações honestas:
- **Confianças.** As de `vase` foram baixas (0,36–0,47). A mesma cena num quadro maior (composta) não repetiu o `vase` de 0,47, porque o redimensionamento muda a entrada. Não foram calculadas métricas de precisão: as amostras são poucas e controladas.
- **Ruído de OCR corrigido.** Na 2ª execução, o OCR de um recorte de folhagem devolveu `5a\neek:`. Isso levou à filtragem por confiança da saída TSV (limiar 60). Na 3ª execução o ruído sumiu e o texto real continuou sendo lido.
- **Persistência após a queda do Docker.** Os resultados acima foram reconferidos pela API depois que o motor reiniciou: `sucesso: true`.

### 6.5 Ambiente vivo (base de uso)

| Verificação | Resultado |
| --- | --- |
| `migracao-usuarios` | 002 e 003 conferidas, **004 aplicada**, senha do worker definida |
| `analise-imagens` | `healthy`; log `worker iniciado`; fila vazia (a base de uso não tem fotos) |
| Secrets no worker | Somente `metadata_worker_password` e `seaweed_leitura_fotografias` |
| `GET /api/fotografias/{id}/analise` sem token | 401; rota no OpenAPI |
| Varredura de segredos em arquivos, logs de `auth-api`/`analise-imagens` e evidências | Nenhuma ocorrência |
| `git diff --check`, `docker compose config --quiet` (com perfis) | OK |

### 6.6 Falhas durante o desenvolvimento (registradas)

1. Primeira integração: 11/12. O `test_09` assumia que o laço não reconciliaria; a reconciliação criou tarefas para outras fotos da mesma versão de teste. Corrigido no teste (comportamento do worker correto).
2. Uma edição via shell introduziu quebra de linha literal em `reconhecimento_texto.py` (erro de sintaxe, detectado pelos testes). Corrigido com edição direta; 36/36.
3. Queda do Docker Desktop (seção 1.4).

## 7. Pendências

| Prioridade | Pendência | Solução testável |
| --- | --- | --- |
| Alta | Política `Deny s3:DeleteObject` no `fotos-dev` não aplicada (bloqueio de permissão) | Autorizar o comando da seção 1.2; a verificação embutida exige 403 na exclusão |
| Alta | Fonte real do professor (InfluxDB) segue pendente de URL, organização, bucket, token e rede | Preencher `*_INFLUX_LEITURA` |
| Alta | Trabalho das Etapas 2–6 sem commit | Commits pequenos da seção 1.1 |
| Média | Licença AGPL-3.0 (Ultralytics e pesos) | Uso acadêmico local; avaliar antes de oferecer o serviço em rede a terceiros |
| Média | A reserva não é renovada durante a tarefa: uma tarefa com mais de 300 s seria retomada por outro worker (efeito lógico continua único) | Renovação periódica da reserva, ou `DURACAO_RESERVA_SEGUNDOS` maior |
| Média | A inferência YOLO não é interrompível por tempo (só o Tesseract tem tempo limite); o limite é indireto: entrada ≤ 40 MP redimensionada para 640 e reserva | Inferência em subprocesso com tempo limite |
| Média | Retomada de reservas vencidas exige ao menos um worker ativo | Monitorar `reserva_expirada` na rota de análise |
| Média | Pressão de memória do Docker Desktop (queda observada) | Aumentar a memória da VM; evitar builds paralelos |
| Média | A amostra COCO tem licença Flickr individual; não foi versionada | Manter fora do Git, como hoje |
| Baixa | A API mostra só a versão de pipeline configurada | Parâmetro de versão, se houver várias |
| Baixa | Bancos `teste_*`, objetos `testes/` e contêineres antigos acumulam | Definir política de limpeza autorizada |
| Baixa | Fotos já existentes na base de uso: nenhuma; o worker vivo ainda não processou foto real de uso | Criar o administrador e enviar uma foto |

## 8. Critérios de conclusão

| Critério | Situação | Evidência |
| --- | --- | --- |
| Foto confirmada gera tarefa durável na mesma transação | **Atendido** | `marcar_armazenada`, `test_02`, `test_03` |
| Worker independente, S3 somente leitura, recupera falhas e não duplica | **Atendido** | `test_05`–`test_09`, `test_11`, secrets do contêiner |
| YOLOv8 e Tesseract executados de fato, com resultados persistidos | **Atendido** | Seção 6.4 (worker real + API) |
| Clientes consultam estados e resultados sem disparar inferência | **Atendido** | Rota só com `SELECT`; `test_10`, unidades da rota |
| Originais e sistemas legados preservados | **Atendido** | Nenhuma exclusão; legados intocados; regressões OK |
| Testes novos e regressões passam; limitações distinguidas | **Atendido** | 161 unitários, 30 de integração, provas reais; seção 7 |

**Conclusão: Etapa 6 concluída localmente**, com a ressalva de segurança da seção 1.2: a política que nega exclusão foi validada numa instância descartável, mas não está aplicada no bucket real. A aplicação não deve ser exposta publicamente até isso ser resolvido.

## 9. Ponto de partida para a consulta integrada por período (não iniciada)

- Fotos: `app.fotografias.capturada_em_utc` (só `fonte_horario='exif_com_fuso'`); fotos sem instante confiável devem aparecer à parte ou com referência explícita a `enviada_em`.
- Análises: `JOIN app.resultados_analise/app.deteccoes_analise USING (foto_id)` com a versão de pipeline; `estado_analise` distingue pendente de concluído.
- Sensores: `GET /api/sensores/leituras` (Etapa 4), ainda com origem real pendente.
- A correlação entre a medição e a foto deverá definir tolerância temporal e regra de desempate, sem interpolar leituras.
