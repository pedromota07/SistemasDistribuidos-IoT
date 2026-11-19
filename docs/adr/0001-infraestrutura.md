# ADR 0001 — SeaweedFS e PostgreSQL locais, separados do legado

Status: adotada para desenvolvimento na Etapa 2, 18/11/2026. Não constitui implantação de produção.

## Contexto e decisão de metadados

A futura API escreverá identidades e fotos, enquanto um worker escreverá estados e resultados. São processos distintos com concorrência potencial.

| Critério | SQLite | PostgreSQL |
| --- | --- | --- |
| Instalação | Arquivo, simples em processo único | Serviço adicional e credenciais |
| Escritores concorrentes | Escritas serializadas; exige cuidado com locks e compartilhamento | Banco cliente-servidor com transações e controle de concorrência |
| Volume entre processos | Compartilhar arquivo exige desenho explícito de acesso/locking | Aplicações acessam por protocolo, não montam o diretório de dados |
| Tarefas duráveis | Possível com escritor único e protocolo próprio | Adequado ao desenho de locks de linha, leases e várias instâncias |
| Persistência | Arquivo e backups coordenados | Volume próprio e backups do banco |

**Decisão:** PostgreSQL, evitando compartilhar SQLite entre API e worker escritores. O custo de um serviço extra é justificado pelo modelo final. Não será adicionado Redis/RabbitMQ apenas para tarefas; a proposta inicial é fila transacional em PostgreSQL, ainda não implementada.

A imagem `postgres:17-alpine` foi fixada pelo digest resolvido; o binário executado reportou 17.12. O volume está no caminho exigido por essa versão. Não trocar de versão principal ou mover o volume sem migração planejada. [A documentação oficial da imagem](https://hub.docker.com/_/postgres) informa que scripts de init só rodam em diretórios vazios.

`001-init.sh` cria `metadata_app` sem superuser/create role/create database, schema `app` reservado e tabela `infra_validation.probes`. A conta de aplicação tem apenas CONNECT/USAGE e SELECT/INSERT na tabela de prova; não pode excluir suas linhas. Não há tabelas humanas/fotos/resultados ainda. Migrações futuras terão credencial separada; não dar privilégios DDL à aplicação em execução.

## Decisão de objetos

SeaweedFS é o armazenamento exigido pelo objetivo final. O gateway S3 permite reaproveitar o padrão boto3 existente, **após validar as operações**, sem presumir equivalência completa com MinIO.

Para um laboratório em host único, foi escolhido um contêiner `weed server -s3`, que reúne master, volume server, filer e gateway. O índice do filer usa LevelDB2 em `/data/filerldb2`, dentro do mesmo volume persistente. Volume de blobs sem índice persistente seria insuficiente.

A imagem `chrislusf/seaweedfs:4.54` foi fixada por digest; `weed version` confirmou 4.54, commit `5ef99c1d8`. Não é alegação de ausência de vulnerabilidades. A [documentação S3](https://github.com/seaweedfs/seaweedfs/wiki/Amazon-S3-API) confirma esse modo de operação; a [documentação de credenciais](https://github.com/seaweedfs/seaweedfs/wiki/S3-Credentials) alerta que ausência de credenciais pode permitir acesso anônimo. Por isso um JSON não vazio é obrigatório no início.

Três identidades estáticas, todas restritas a `fotos-dev`:

- `bootstrap`: administração e leitura/listagem do bucket para sua preparação/verificação.
- `uploader`: `Write:fotos-dev`, sem leitura, listagem ou administração.
- `reader`: `Read:fotos-dev`, sem escrita ou administração.

O mecanismo básico `Write` também inclui operações de cópia/exclusão de objetos, conforme a documentação. É uma permissão por bucket, não uma promessa de “somente PutObject”. Nenhuma exclusão é feita nesta etapa. Antes do upload de negócio, granularidade adicional deve ser aplicada por política IAM/bucket se for necessário negar essas operações ao backend; não reutilizar a credencial de bootstrap na API. As pessoas nunca recebem chaves S3.

O contêiner de validação tem os três pares de teste para verificar autorização e criar o bucket; sua montagem de segredos não é o modelo de credenciais da futura API/worker. Configurações reais ficam em `.secrets/`, montadas somente para leitura via Compose secrets. Isso não cifra os arquivos no disco do host. Preservar o acesso do usuário local e não compartilhar `.env`/`.secrets` via Git, logs ou canais públicos.

## Coexistência, limites e migração futura

Nenhum bloco legado foi removido; câmera continua em `http://minio:9000`. Volumes novos não usam `minio_data` nem volumes InfluxDB. O perfil novo é opt-in. Não houve migração de objetos antigos nem inicialização/reinício dos serviços legados.

Migração somente na Etapa 5: inventariar fonte autorizada, copiar para destino privado, validar contagem/hash/metadados, testar acesso autorizado e manter a fonte como recuperação. A migração não deve apagar MinIO automaticamente. A troca do adaptador da câmera deve ser separada da validação de infraestrutura.

Nginx está planejado para a Etapa 8. O laboratório usa rede interna sem TLS; não é ambiente público. Um host, um nó, um volume de cada banco não oferecem alta disponibilidade. Backups/restauração, rotação de segredos e retenção são trabalhos posteriores explícitos, não garantias implícitas do Compose.
