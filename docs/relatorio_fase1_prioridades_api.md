# Fase 1 — Prioridades altas da API

Auditoria local de 23/11/2026, com base no commit `dfeead4`.

**Parecer.** A ambiguidade entre os dois modos novos de OCR foi corrigida e validada. A proteção contra perda ou substituição no SeaweedFS 4.54 está **pendente**. A política testada bloqueou exclusão, mas a credencial de escrita continuou capaz de substituir uma chave existente.

## 1. Situação inicial

O diff inicial continha 22 arquivos rastreados modificados, `tests/test_compartilhar_api.py` novo e índice sem alterações. A leitura cobriu todo o diff e o arquivo novo antes das edições.

- Fotografias e armazenamento já tinham mudanças em `docs/arquitetura_alvo.md`, `docs/contratos.md`, `docs/fotografias.md`, nos três arquivos da política e da sonda, no adaptador S3, no serviço de fotografias e nos seus testes.
- OCR já tinha mudanças no Compose, na documentação, na integração, na configuração, no CLI, no repositório e no laço do worker e em dois arquivos de testes do worker.
- Compartilhamento e inicialização local já tinham mudanças no `README.md`, nos scripts `compartilhar_api.py` e `init_env.py` e nos testes correspondentes. O trecho de OCR do README recebeu uma atualização pontual nesta fase.

## 2. Correções que já existiam

- A API gravava com `If-None-Match: *`. A confirmação e a reconciliação de reservas já consultavam os bytes via GET, comparando tamanho, metadados e SHA-256. O download e o worker já conferiam os bytes contra o registro do PostgreSQL.
- A política proposta negava exclusão de objetos e de versões. A sonda inicial já observava a recusa de exclusão e o sucesso da sobrescrita sem precondição, mas ainda emitia `aprovado: true`.
- O worker já aceitava desligar a reconciliação automática e enfileirar uma foto pelo UUID. A unicidade SQL por `(foto_id, versao_pipeline)` já impedia duplicatas na mesma versão. Os dois modos de OCR ainda usavam o mesmo ID de versão.

## 3. Correções adicionais

- A repetição de um upload já concluído volta a conferir o objeto. Bytes divergentes ou objeto ausente produzem erro de integridade em vez de HTTP 200. A linha e o objeto ficam disponíveis para investigação.
- A sonda agora mede leitura anônima, exclusão em lote de dois objetos, preservação dos bytes e sobrescrita. A aprovação completa exige o bloqueio da sobrescrita. A política experimental de PUT roda exclusivamente na instância descartável.
- O Compose fornece a mesma base de versão e o mesmo modo de OCR à API e ao worker. IDs novos têm sufixo `-ocr-det` para modo `0` ou `-ocr-sempre` para modo `1`. Configurações com sufixo explícito incompatível são rejeitadas.
- O padrão `OCR_SEM_DETECCAO=0` exige as classes `cup`, `vase` e `potted plant` na configuração do worker. A reconciliação geral passa a exigir opt-in com `RECONCILIAR_TAREFAS_ANALISE=1`. Novos uploads e o comando por UUID seguem enfileirando de forma idempotente.
- A consulta aceita `?versao_pipeline=<id-exato>` para ler versões históricas. Sem parâmetro, devolve a versão ativa. Alterações em outros parâmetros de inferência continuam exigindo uma nova versão base.

## 4. Arquivos editados nesta fase

| Área | Arquivos |
| --- | --- |
| Configuração | `docker-compose.yml` |
| API | `services/auth-api/auth_service/{main,consulta_analises,repositorio_fotografias,servico_fotografias}.py` |
| Worker | `services/analise-imagens/analise_imagens/configuracao.py` |
| Validação | `infra/validation/{sonda_politica_exclusao,test_integracao_analises}.py` |
| Testes | `services/auth-api/tests/{test_consulta_analises,test_fotografias}.py`, `services/analise-imagens/tests/{test_leitor_e_configuracao,test_tarefas_analise}.py`, `tests/test_configuracao_infraestrutura.py` |
| Documentação | `README.md`, `docs/analise_imagens.md`, `docs/fotografias.md` e este relatório |

## 5. Evidência do SeaweedFS

Teste com a imagem SeaweedFS 4.54 fixada pelo Compose, em rede Docker interna e bucket descartável, com credenciais aleatórias e dados em tmpfs. A política de exclusão foi aceita com HTTP 204 e lida de volta com HTTP 200. [JSON da sonda](../.local/sonda-politica-exclusao-8dbb6a7be6f7.json).

| Operação | Sem política | Com política de exclusão |
| --- | --- | --- |
| PUT condicional em chave nova | 200 | 200 |
| PUT condicional repetido | 412, bytes preservados | 412, bytes preservados |
| GET com `reader` | Bytes originais | Bytes originais |
| DELETE de objeto existente | 204, objeto removido | 403, bytes preservados |
| DELETE de dois objetos | 200, ambos removidos | 200 com dois `AccessDenied`, ambos os originais preservados |
| PUT sem condição em chave existente | 200, bytes alterados | 200, bytes alterados |
| GET anônimo | 403 | 403 |

A integração confirmou também 403 para GET, LIST e alteração de política pelo `uploader`, para PUT e DELETE pelo `reader` e para LIST e PUT anônimos.

A política experimental que exige `s3:if-none-match` com a condição `Null` foi aceita, mas respondeu 403 inclusive ao primeiro PUT válido com `If-None-Match: *`. Ela preservou os bytes ao bloquear a escrita legítima e a sobrescrita. O critério de proteção completa permaneceu reprovado.

## 6. Evidência do versionamento do OCR

As provas HTTP usaram API FastAPI, YOLOv8s, Tesseract, PostgreSQL e SeaweedFS reais no projeto Docker isolado `fase1api20261123`. Ambos os uploads foram recuperados byte a byte, com SHA-256 registrado. [Respostas HTTP e hashes](../.local/fase1-20261123/ocr-http-real.json).

| Amostra | Versão consultada | Resultado |
| --- | --- | --- |
| JPEG original do vaso `CASA` | `yolov8s-coco-tesseract-v3-ocr-det`, consulta padrão | `cup`, confiança 0,3509, OCR `CASA` na imagem e na região |
| Cartão `CASA TESTE`, sem classe de interesse | `yolov8s-coco-tesseract-v3-ocr-det`, consulta padrão | Zero detecções, `nao_executado`, motivo `sem_deteccao_relevante` |
| Mesmo cartão | `yolov8s-coco-tesseract-v3-ocr-sempre`, consulta explícita | Zero detecções, `texto_encontrado` com `CASA TESTE` |

O CLI criou uma tarefa para a versão alternativa do cartão e devolveu zero na repetição. O vaso ficou apenas com a tarefa da versão padrão. O teste de integração gravou um resultado histórico sintético com o ID original `yolov8s-coco-tesseract-v3`, conferiu a preservação da linha após o enfileiramento seletivo e recuperou o histórico pela API. A consulta padrão continuou selecionando a versão ativa.

## 7. Testes

| Suíte ou prova | Resultado |
| --- | --- |
| Base local antes das edições | 30 testes da raiz, 97 da API e 65 do worker aprovados. A sonda inicial já reproduzia a sobrescrita |
| Configuração, API e worker após as edições | 30 da raiz, 100 da API e 66 do worker aprovados. Os testes do worker incluem o Tesseract instalado |
| Integração com PostgreSQL e SeaweedFS, serviços reais | 9 de usuários, 9 de fotografias e 14 de análises aprovados. O caso que prepara amostras ficou pendente na primeira execução e passou em execução específica com JPEG montado |
| Prova HTTP com inferência real | Modos `0` e `1` validados em respostas persistidas. A primeira coleta parou ao tentar interpretar como JSON a mensagem de inicialização do Ultralytics junto à saída do CLI. A confirmação retomou os mesmos IDs e consultou os resultados já produzidos |
| Política descartável | Exclusão, PUT condicional e isolamento de leitura aprovados. Sobrescrita sem condição reprovada, com saída 1 da sonda |

A prova cobriu DELETE de objeto atual, inclusive em lote. Exclusão de versão específica, fluxos de cópia e multipart e implantação em ambientes externos ficaram fora da execução.

## 8. Vulnerabilidades e alternativa

No perfil em que `uploader` recebe `Write`, a credencial pode sobrescrever o objeto diretamente. A exclusão também é permitida na configuração base sem política. O PUT condicional e a checagem do SHA-256 protegem o fluxo da API e detectam divergência, mas a detecção não recupera os bytes substituídos.

A alternativa mínima para garantir a proteção na camada S3 é usar para as fotografias um bucket ou backend capaz de impor criação condicional no servidor com `If-None-Match: *` e negar exclusão ao escritor. A validação de compatibilidade deve incluir PUT novo, repetição, PUT incondicional, exclusão e preservação do original. Amazon S3 documenta a imposição de escrita condicional por política. [Documentação oficial](https://docs.aws.amazon.com/AmazonS3/latest/userguide/conditional-writes-enforce.html).

## 9. Impacto nos dados existentes

As gravações de teste e migrações 002 a 005 ocorreram em bancos e buckets isolados. O bucket principal não recebeu a política. Nenhum arquivo das migrações existentes foi alterado. As credenciais geradas foram exclusivas da cópia de teste em `.local/fase1-20261123/ambiente`. Os volumes do projeto de teste foram preservados.

Na implantação futura, tarefas e resultados históricos conservam seus IDs. A v3 histórica continua ambígua quanto ao modo usado quando faltam evidências de configuração. O worker cuida da fila da sua versão ativa e nenhuma tarefa histórica é migrada implicitamente. A consulta explícita permite ler resultados anteriores.

## 10. Parecer final

- **OCR — resolvido para os dois modos auditados.** Identificadores distintos, teste real com e sem detecção, consulta versionada e preservação de histórico.
- **SeaweedFS — pendente.** Exclusão bloqueada no ambiente de teste com a política. A garantia contra sobrescrita pela credencial `uploader` exige uma proteção efetiva no backend. A aplicação ao bucket principal permanece sujeita a autorização.
