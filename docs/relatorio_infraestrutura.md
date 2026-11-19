# Etapa 2 — Relatório de arquitetura e infraestrutura local

> Registro histórico: preserva o estado observado na etapa original. A autenticação humana posterior está documentada em [autenticação](autenticacao.md).

Data: 18/11/2026 (America/Sao_Paulo). Branch local: `feat/etapa-02-arquitetura-infra`.
Base preservada: `608ef263b02bc572cd0ea22ade2f1b5e3558b3e6`.

**Resultado: Etapa 2 concluída no escopo de desenvolvimento local.** Arquitetura e contratos documentados; SeaweedFS privado e PostgreSQL em execução; upload/download, autorização e persistência após reinício comprovados. Isso não aprova uma implantação pública nem implementa as funcionalidades das etapas 3–8.

## 1. O que mudou

O trabalho continuou no repositório existente, preservando `docs/diagnostico_repositorio.md`, que já estava não rastreado. A branch foi criada sem checkout forçado, stash, reset, merge, commit ou alteração remota. O sandbox bloqueava escrita em `.git`; a criação da branch ocorreu com autorização fora dele.

| Arquivos criados | Razão técnica |
| --- | --- |
| `docs/arquitetura_alvo.md` | Responsabilidades, fluxo final, comunicação e isolamento da fonte externa |
| `docs/contratos.md` | Propostas de identidade, sensores, upload, horário, análise, consulta e idempotência |
| `docs/adr/0001-infraestrutura.md` | Escolha de PostgreSQL, modo SeaweedFS, permissões e coexistência |
| `docs/relatorio_infraestrutura.md` | Esta evidência e ponto de passagem para a Etapa 3 |
| `infra/seaweedfs/filer.toml` | Índice LevelDB2 persistente em `/data/filerldb2` |
| `infra/postgres/001-init.sh` | Bootstrap de banco vazio, conta limitada e tabela de prova |
| `infra/validation/Dockerfile`, `requirements.txt`, `constraints.txt` | Ambiente Python 3.11 com dependências diretas e 28 versões resolvidas fixadas |
| `scripts/inicializar_ambiente_local.py` | Configuração segura sem sobrescrever credenciais preexistentes |
| `scripts/executar_testes_unitarios.py` | Execução separada das três suítes existentes |
| `scripts/testar_armazenamento.py` | Operações S3/SQL reais em destinos locais fixos, sem exclusões |
| `scripts/validar_infraestrutura.py` | Checagem de isolamento, orquestração de reinício restrito e evidências |
| `tests/test_configuracao_infraestrutura.py` | Quatro testes de preservação/configuração/permissões |
| `.dockerignore` | Exclui segredos, Git, fotos e dados locais do contexto de build |

| Arquivos alterados | Diferença objetiva |
| --- | --- |
| `docker-compose.yml` | Acrescenta serviços `seaweedfs`, `metadata-db`, `infra-validation`, profiles, rede, dois volumes e secrets; mantém os oito serviços antigos |
| `.env.example` | Acrescenta nomes novos com marcadores ilustrativos, sem credenciais reais |
| `.gitignore` | Exclui `.secrets/` e `.local/` |
| `scripts/init_env.py` | Gera valores aleatórios também para as novas chaves de configuração no template |
| `services/sensor-simulator/app/sensor.py` | `SensorConfig` valida ID/tipo/unidade conforme o ingestor |
| `tests/test_sensor.py` | Três regressões novas de limites e compatibilidade produtor/consumidor |
| `README.md` | Instruções PowerShell seguras, diagnóstico Docker e separação de etapas históricas |
| `docs/decisoes.md` | Referência à nova ADR, sem apagar histórico |

Arquivos **locais ignorados**, não destinados ao Git: `.env`, três arquivos em `.secrets/` e evidência JSON em `.local/`. Seus valores não são reproduzidos neste relatório. O relatório da Etapa 1 foi preservado.

## 2. Ambiente recuperado e versões

Git `2.54.0.windows.1`, Compose `v5.1.4`, Docker Engine `29.5.3`. Python do host `3.14.3`; as três suítes completas foram executadas no contêiner Python 3.11.

A falha inicial tinha dois aspectos: o sandbox não conseguia ler configuração/contextos pessoais do Docker; fora dele, `docker context ls` identificou `desktop-linux`, mas seu pipe também não existia. O Docker Desktop estava parado. Foi iniciado com `Start-Process -WindowStyle Hidden`; o Engine respondeu depois disso. Não foi necessário mudar permissões, resetar Docker, apagar volumes, reinstalar ou alterar contexto global.

O inventário inicial do daemon recuperado (`docker ps -a`, `docker volume ls`, `docker image ls`) não listou recursos nesse contexto. Isso não autoriza presumir ausência de dados em outros contextos/máquinas. Nenhum recurso legado foi apagado ou migrado.

| Imagem nova executada | Versão confirmada | Digest fixado |
| --- | --- | --- |
| `chrislusf/seaweedfs:4.54` | `4.54`, commit `5ef99c1d8`, linux/amd64 | `sha256:4b42c212543a0acd4c0e675215ecdcaf62a186ef98def76c7e12701871222d15` |
| `postgres:17-alpine` | PostgreSQL `17.12` | `sha256:526f86d93c6ea08fd3f1fe5605650cacc781b2c6013169a0ad8f42c7d3d84f32` |
| `python:3.11-slim` | Python **3.11.18**, confirmado pelo runner final | `sha256:07d4824036af339fa1b6ef769cc99d9c10a141769538b52b3b597c84f7a7b535` |

As versões foram escolhidas/verificadas por documentação oficial e execução; os links estão na arquitetura e ADR. Não foi feita auditoria de vulnerabilidades das imagens. `constraints.txt` fixa dependências do runner, sem mudar os requisitos diretos dos serviços legados; não fixa hashes dos wheels nem substitui uma política de atualização.

## 3. Como funciona agora

```mermaid
flowchart LR
    V[Validador isolado] -->|S3 assinado| S[SeaweedFS: gateway + filer + master + volume]
    S --> SV[(seaweedfs_v2_data: bytes e indice)]
    V -->|SQL com conta limitada| P[PostgreSQL]
    P --> PV[(metadata_v2_data: prova de metadados)]
    V --> E[Evidencia JSON local sem segredos]
    L[Servicos legados preservados] --> M[MinIO e InfluxDB locais legados]
```

SeaweedFS guarda **conteúdo binário**; PostgreSQL guarda **informação estruturada**. A prova desta etapa grava um PNG e registra sua chave/hash no banco, demonstrando o vínculo entre ambos sem construir uma API de negócio. Os sensores reais continuarão na fonte do professor, nunca acessada nesta etapa. O desenho futuro prevê consulta somente leitura separada do ingestor local de escrita.

O PostgreSQL foi preferido ao SQLite porque API e worker serão escritores independentes. A tabela atual `infra_validation.probes` é somente diagnóstico. Schema `app` foi reservado; tabelas humanas, fotos, tarefas e resultados serão introduzidas por migrações das próximas etapas. A conta `metadata_app` não é superuser, não cria bancos/roles/schema, não tem DELETE na tabela de prova.

SeaweedFS usa configuração estática obrigatória, sem identidade anônima, com bootstrap, uploader e reader separados e restritos a `fotos-dev`. O cliente de leitura não escreve; o de escrita não lê nem administra o bucket. O papel básico `Write` também permite cópia/exclusão dentro do bucket: essa granularidade é documentada, sem conceder administração. Políticas mais finas deverão anteceder uso de negócio quando exigidas; nenhum código de exclusão foi adicionado ao teste.

Os volumes novos são `sistemasdistribuidos-iot_seaweedfs_v2_data` e `sistemasdistribuidos-iot_metadata_v2_data`. Master, filer e volume server são subcomponentes do mesmo processo SeaweedFS, sem alegação de cluster. A rede `infra-v2-net` é interna e distinta de `sd-net`.

O PostgreSQL não publica porta. O vínculo SeaweedFS `127.0.0.1:8333` consta na configuração, mas neste Engine não houve publicação efetiva na rede `internal` (`NetworkSettings.Ports` vazio para esse vínculo). O endpoint funcional validado é `http://seaweedfs:8333` entre contêineres dessa rede. Não foi prometido acesso pelo navegador. Interfaces não S3 permanecem sem publicação no host; a futura API deve ser a fronteira de autorização humana.

## 4. Comandos executados e resultados

Comandos abaixo resumem o que foi efetivamente feito, sem incluir valores secretos. Não são instruções para executar E2E legados.

| Verificação/comando | Resultado |
| --- | --- |
| `git status --short --branch`, branch e remotos | Base conferida; relatório prévio não rastreado preservado |
| `git switch -c feat/etapa-02-arquitetura-infra` | Branch local criada após autorização para escrita em `.git` |
| `docker context ls`, `docker info --format '{{.ServerVersion}}'` | Contexto real identificado; Engine recuperado após iniciar Desktop |
| `python -B scripts/inicializar_ambiente_local.py` | `.env` criado com valores aleatórios; secrets materializados sem saída de valores |
| `git check-ignore .env .secrets/seaweed-s3.json` | Ambos ignorados |
| `docker compose --profile infra-v2 --profile tools config --quiet` | Passou com configuração local real |
| `docker pull` das três imagens da seção 2 | Imagens baixadas; digests depois fixados nos arquivos |
| `docker compose --profile infra-v2 up -d --no-deps seaweedfs metadata-db` | Somente dois serviços novos, dois volumes e rede nova criados |
| `docker compose --profile tools build infra-validation` | Build com dependências do projeto passou; build final usa constraints e `pip check` |
| `docker compose --profile tools run --no-deps --name etapa02-unit-tests infra-validation` | **40 testes passaram**: 20 raiz, 12 auth e 8 câmera |
| `python -B scripts/validar_infraestrutura.py --restart-isolated` | **Passou**: escrita/leitura, privacidade, permissões, SQL e persistência após reinício |
| `docker compose exec -T seaweedfs weed version` | Versão SeaweedFS confirmada |
| `docker compose exec -T metadata-db postgres --version` | Versão PostgreSQL confirmada |
| Comparação das configurações resolvidas de HEAD e árvore local, mantidas somente em memória | **Oito serviços legados, quatro volumes e rede `sd-net` idênticos** |
| `pip freeze` do runner, saída validada e salva como constraints | 28 pacotes fixados, sem URLs/credenciais |
| Build final com constraints e `pip check` | Passou: `No broken requirements found` |
| `docker compose --profile tools run --no-deps --name etapa02-unit-final infra-validation` | As **40 unidades passaram novamente** na imagem final, Python 3.11.18 |
| Análise AST com gramática Python 3.11 | 31 arquivos Python passaram, sem execução de entrypoints |
| Revisão dos quatro documentos novos | UTF-8, blocos Markdown e links locais verificados |
| `git diff --check` | Sem erros; apenas aviso de conversão futura LF/CRLF no template |
| Comparação privada de segredos contra arquivos candidatos ao Git | Nenhum valor privado encontrado; `.env`, `.secrets/` e `.local/` excluídos |

As 40 unidades são as 33 anteriores mais sete novas (três de contrato e quatro de configuração). A suíte raiz também passou no host com 20 testes; esse resultado não substitui a execução completa no contêiner. Os 20 testes de auth/câmera antes bloqueados agora executaram de fato. Os testes existentes usam mocks para HTTP/S3; os testes novos de infraestrutura fazem as operações reais descritas abaixo.

### Evidência de persistência

Execução: `fada771e-30ed-4fc2-8fde-7a408acdaf7d`.
Arquivo local: `.local/etapa02-fada771e-30ed-4fc2-8fde-7a408acdaf7d.json` (ignorado pelo Git; sem segredos).

| Propriedade | Resultado antes e depois do reinício |
| --- | --- |
| Chave | `etapa02/fada771e-30ed-4fc2-8fde-7a408acdaf7d/original.png` |
| Imagem | PNG sintético 8×8, **77 bytes** |
| SHA-256 | `4f9878002c203c3c4b10bfb5ab6806f62a0cab1c6eae706b30d3c5d1a0628117` |
| Download | Bytes idênticos ao original |
| MIME e metadados | `image/png`, `foto-id` e `sha256` preservados |
| Acesso anônimo GET/listagem/PUT | HTTP **403** em todos |
| Uploader lendo objeto ou consultando política administrativa | HTTP **403** |
| Reader escrevendo ou listando bucket fora do escopo | HTTP **403** |
| SQL | INSERT e SELECT autenticados; mesma chave/hash consultada após reinício |
| Privilégios SQL | Sem superuser, criação de roles/bancos/schema e DELETE na tabela de prova |
| Recursos reiniciados | Apenas `seaweedfs` e `metadata-db`, após conferir labels/rede/volumes exclusivos |
| Identidades de recursos | IDs de contêineres e nomes de volumes iguais antes/depois |

O teste verificou que nenhum outro contêiner montava os volumes novos. Os objetos, a linha SQL e os contêineres encerrados de teste foram mantidos; nenhum script de limpeza foi executado. Permaneceram saudáveis os dois serviços novos. Não se trata apenas de sintaxe ou healthcheck: houve gravação, commit, leitura e recuperação real após reinício.

### Não executado nesta etapa

- E2E legados de sensor, ingestão, câmera, autenticação e infraestrutura: incluem operações fora do escopo, como exclusões, reinícios ou escritos em serviços antigos.
- Consultas ou alterações na VPS/InfluxDB do professor: nenhuma.
- Teste de migração MinIO → SeaweedFS: não iniciado; câmera continua com configuração MinIO.
- Testes de login humano, upload HTTP, EXIF, YOLOv8, Tesseract, consulta temporal, Nginx e Bruno: funcionalidades futuras, sem alegação de implementação.
- Backup/restauração de desastre, crash físico, alta disponibilidade, carga e segurança de exposição pública: não avaliados.

## 5. Problemas resolvidos e limitações restantes

Resolvidos: daemon parado, acesso ao contexto fora do sandbox, dependências ausentes nas suítes, ausência de configuração local, falta de storage/metadados novos e divergência de limites ID/tipo/unidade entre produtor e ingestor.

Limitações explícitas, que não impedem a infraestrutura de desenvolvimento desta etapa:

1. Sem TLS/HA/backups automatizados; dados persistentes dependem do disco local. Reinício seguro não é ensaio de perda de disco.
2. Credenciais estáticas em arquivos locais; Compose secrets não cifra o host. Rotação exige procedimento próprio, e volume PostgreSQL existente não reaplica init.
3. Test runner recebe credenciais de bootstrap somente para validação. A API/worker futura deve receber exclusivamente suas credenciais necessárias. `Write` S3 básico inclui exclusão; a granularidade exigida pelo fluxo de negócio deve ser refinada antes da Etapa 5.
4. Porta S3 do host não é a interface comprovada nesta rede interna; usar o runner/conexão interna. Entrada de usuários ficará para a API/Nginx planejados.
5. Registros e contêineres de prova permanecem e ocupam pouco espaço. Não há limpeza automática, por determinação de preservação. O Compose avisou sobre contêineres de execução anterior considerados órfãos; são os testes preservados. Não foi usado `--remove-orphans`.
6. Conhecimento do schema/credencial somente leitura do professor ainda falta. Nenhum nome de bucket/measurement real foi inventado; os campos pretendidos são propostas sujeitas à validação futura.
7. Conta, permissões e tabelas de negócio ainda não existem; a tabela de infraestrutura não deve ser usada como tabela definitiva de fotos.
8. Os scripts legados continuam com seus efeitos colaterais documentados; não foram silenciosamente modificados nem executados.

## 6. Critérios de conclusão

| Critério da solicitação | Situação |
| --- | --- |
| Arquitetura-alvo e contratos documentados | Atendido: documentos e ADR, com propostas separadas do implementado |
| Compose e `.env` local sem credenciais no Git | Atendido: validação real e regras de exclusão; nenhum commit feito |
| SeaweedFS privado, upload/download com bytes preservados | Atendido: S3 assinado, metadata/MIME/hash e negativas HTTP 403 |
| Arquivo preservado após reinício seguro | Atendido: mesma chave/hash e mesmos recursos após isolamento verificado |
| Metadados escolhidos e infraestrutura/teste inicial validados | Atendido: PostgreSQL, conta limitada, registro persistido e recuperado |
| Legado preservado | Atendido: configuração resolvida idêntica; nenhum recurso legado operado ou removido |
| Testes e limites registrados | Atendido: resultados desta sessão, não executados e limites acima |

## 7. Ponto de partida para a Etapa 3

Iniciar somente mediante solicitação: implementar autenticação **humana** na API FastAPI existente, com migração de usuários PostgreSQL, hash de senha adequado, bootstrap controlado de administrador, login/validação de token e autorização por papel/propriedade. Manter cliente OAuth2 legado distinto da pessoa autenticada; definir audiencia/revogação e testes 401/403.

Não é necessário criar outro projeto nem presumir autenticador dos colegas. SeaweedFS/PostgreSQL e os contratos estão disponíveis como base. Nenhum endpoint humano foi acrescentado nesta etapa; não houve commit, merge, push ou avanço automático para a Etapa 3.
