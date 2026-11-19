# Decisões de arquitetura

## Autenticação humana implementada — 19/11/2026

- Evoluímos a FastAPI existente, sem criar outro autenticador. Pessoas possuem UUID e papel persistidos em `app.usuarios`; o `client_credentials` legado continua exclusivo de aplicações.
- bcrypt custo 12 e limite explícito de 72 bytes UTF-8, sem truncamento. Login normalizado com unicidade no banco, sem cadastro público; primeiro administrador somente por comando local interativo sem senha padrão.
- JWT humano usa chave, audiência e tipo próprios. Tokens de serviço agora exigem `tipo=servico`, requerendo reemissão dos anteriores. A validação humana consulta conta ativa, versão e papel atuais no PostgreSQL; isso revoga permissões em novas requisições e cria dependência síncrona do banco.
- Gatilho incrementa a versão ao mudar papel/estado/hash; reativação não restaura tokens anteriores. Não há logout individual nem refresh token.
- Migração explícita transacional com checksum, em vez de depender de initdb em volume vazio. API usa `metadata_app`; senha administrativa fica somente nos comandos de migração/integração.
- API e banco pertencem ao perfil `infra-v2`; API conecta as duas redes existentes, banco continua privado. Limite por IP em memória e desativação de confiança automática em proxy atendem somente ao ambiente local atual.
- Foram aprovados 59 testes unitários e oito integrações PostgreSQL. Contas de teste ficam em banco separado, preservado; não há usuário padrão na base de uso.

Contratos, comandos, arquivos, resultados e limitações: [autenticação](autenticacao.md).
As decisões abaixo são registros históricos. Propostas antigas de OIDC não descrevem
o login local implementado nesta entrega; OIDC pode ser avaliado em implantação futura.

## Atualização — Etapa 2 da arquitetura final (18/11/2026)

Foi adotada a [ADR 0001](adr/0001-infraestrutura.md): SeaweedFS S3 privado e
PostgreSQL em perfil/rede/volumes separados do legado. A câmera continua usando
MinIO. A arquitetura futura e os contratos estão em [arquitetura-alvo](arquitetura_alvo.md)
e [contratos](contratos.md); funcionalidades de negócio ainda são propostas.
Os resultados atuais constam no [relatório da Etapa 2](relatorio_infraestrutura.md).
As seções seguintes preservam decisões e validações históricas, com numeração anterior.

## Infraestrutura local

- Docker Compose com rede bridge compartilhada `sd-net` e volumes nomeados. Não há dependência de instalação local dos bancos.
- Mosquitto `eclipse-mosquitto:2`, sua configuração e seu volume foram preservados da Etapa 0A. O broker continua permitindo acesso anônimo apenas no ambiente local, com a porta publicada em `127.0.0.1`.
- InfluxDB OSS `2.7.12`, com os volumes `/var/lib/influxdb2` e `/etc/influxdb2`, organização configurável e bucket inicial `sensores`. A versão foi mantida da implementação parcial, com a inicialização e a API efetivamente testadas. O setup só é aplicado em volumes vazios.
- Leituras utilizam timestamps UTC definidos pelo produtor. A ingestão MQTT para InfluxDB já foi implementada na Etapa 2, preservando o horário original no Line Protocol.
- MinIO com um único nó/disco e volume `/data`, adequado ao escopo local. A persistência protege contra a substituição dos containers, mas não contra perda do disco nem substitui backup.
- Portas 1883, 8086, 9000 e 9001 publicadas exclusivamente em `127.0.0.1`. Dentro da rede Docker, a comunicação ocorre pelos nomes dos serviços.

## Distribuição e versão do MinIO

Foi mantida a imagem comunitária já selecionada, após inspeção da origem e execução dos binários, e acrescentado um digest fixo:

```text
ghcr.io/intikhab49/minio-from-source:RELEASE.2025-10-15T17-29-55Z@sha256:1025a6dd8452e6fe8d3fdf16dbce7c18f8417acd22e5abd7376d8322aee5edab
```

Na verificação de 16/11/2026, os manifestos das imagens `minio/minio` e `minio/mc` nas versões consultadas recusaram acesso tanto no Docker Hub quanto no Quay. Isso descreve o resultado das consultas realizadas, sem afirmar indisponibilidade de todos os registros ou tags possíveis.

O [README oficial do MinIO](https://github.com/minio/minio#source-only-distribution) informa a distribuição comunitária somente em código-fonte. O repositório oficial aparece arquivado; não se deve presumir continuidade de atualizações de segurança. Compilar localmente servidor e cliente adicionaria etapas de build e dependências ao trabalho do grupo. Para esta etapa local, optou-se por validar e fixar a distribuição comunitária existente.

A imagem não é oficial, não é endossada pelo MinIO e adiciona confiança no mantenedor externo. O digest identifica o conteúdo baixado e evita mudanças silenciosas de tag; não constitui auditoria de segurança. Uma publicação futura requer reavaliar distribuição, dependências, vulnerabilidades, manutenção e licença.

O [Dockerfile publicado pelo mantenedor](https://github.com/intikhab49/minio-from-source/blob/main/Dockerfile) compila servidor e cliente separadamente, verifica os commits das releases, inclui `curl` e configura usuário sem privilégios. No artefato baixado, foram confirmados:

| Componente | Resultado de execução |
| --- | --- |
| Servidor | `RELEASE.2025-10-15T17-29-55Z`, commit `9e49d5e7a648f00e26f2246f4dc28e6b07f8c84a` |
| Cliente `mc` | `RELEASE.2025-08-13T08-35-41Z`, commit `7394ce0dd2a80935aded936b09fa12cbb3cb8096` |
| Runtime reportado | Go `1.27.3`, `linux/amd64` |
| Usuário | `minio`, UID 100, sem privilégios de root |
| Healthcheck | `curl` disponível; `/minio/health/ready` responde com HTTP 200 |

O servidor e o cliente reportam licença GNU AGPLv3. Consulte as licenças dos projetos de origem antes de redistribuir ou alterar os componentes.

## Inicialização e credenciais

- `.env.example` contém valores ilustrativos. `scripts/init_env.py` cria `.env` sem sobrescrever arquivo existente, usando o gerador criptográfico `secrets` do Python. Senhas têm 32 bytes aleatórios e o token tem 64 bytes, codificados em hexadecimal.
- `.env` é ignorado pelo Git. Valores obrigatórios vazios interrompem a resolução do Compose. Evitar a impressão da configuração resolvida com credenciais; usar `docker compose config --quiet`.
- O `.env` malformado da tentativa anterior foi corrigido antes de iniciar os bancos. Nenhuma credencial real está documentada ou versionada.
- O `minio-init` utiliza o `mc` efetivamente presente na mesma imagem fixada. Um script montado somente para leitura evita ambiguidades de interpretação de comandos multilinha pelo Compose e mantém finais de linha LF por `.gitattributes`.
- O helper espera o MinIO saudável, executa `mc mb --ignore-existing` e aplica `mc anonymous set none`. Pode ser repetido sem apagar objetos. Suas credenciais são fornecidas por ambiente; não grava um alias com senha em arquivo de configuração.
- O healthcheck herdado da imagem é desabilitado apenas no helper, que termina após executar sua tarefa. A prontidão do servidor continua sendo verificada pelo seu próprio healthcheck.
- Credenciais de inicialização do InfluxDB não são mecanismo de rotação. Volumes existentes mantêm usuários e tokens anteriores; preservar o `.env` correspondente.

## Verificação e limites

O script `scripts/test_infra.py` utiliza Python padrão e o Docker Compose, sem SDKs extras. Usa identificadores exclusivos, autentica as operações de dados, exige HTTP 403 para acesso anônimo e testa idempotência. Com `--persistence`, reinicia os três serviços sem remover volumes e verifica os mesmos dados antes de limpar apenas os registros de teste.

Na validação de 16/11/2026 todos esses testes passaram. A inspeção dos logs identificou:

- MinIO: aviso esperado de implantação com um único disco/nó, sem alta disponibilidade.
- InfluxDB: aviso de argumento interno `nats-port` descontinuado; não impediu inicialização, consultas ou persistência.

Não foram identificadas falhas operacionais relevantes na execução validada. A verificação de versões e funcionalidade não equivale a uma auditoria completa de vulnerabilidades da imagem comunitária.

## Ingestão de séries temporais — Etapa 2

- O serviço `sensor-ingestor` é um processo independente escrito em Python 3.11 com `paho-mqtt` 2.1.0. Ele assina `sensores/+/leituras` com QoS 1.
- O contrato valida o tópico e o `sensor_id`, o UUID, o timestamp UTC ISO 8601 com milissegundos, o tipo, a unidade e o valor numérico finito, limitando payloads a 2 KiB. Eventos inválidos recebem ACK com aviso, sem persistência.
- A escrita é síncrona na API HTTP do InfluxDB 2.x e utiliza o timestamp original. O ACK MQTT é emitido somente após HTTP 204; falhas temporárias são retentadas com espera crescente.
- O consumidor utiliza sessão MQTT persistente e fila de memória com limite de 256 mensagens. Há recuperação automática após reiniciar o InfluxDB, mas não há fila durável no consumidor, garantia absoluta de exatamente uma vez ou proteção contra perda permanente do broker/disco.
- Na medição `leitura_sensor`, `sensor_id`, `tipo` e `unidade` são tags. `valor` e `event_id` são fields; `event_id` não é tag para evitar cardinalidade excessiva.
- A repetição do mesmo evento (tags e timestamp iguais) produz um único ponto no InfluxDB. Eventos diferentes com timestamp idêntico na mesma série podem se sobrescrever; a deduplicação por UUID independente ainda não existe.
- Por enquanto o consumidor utiliza o token administrativo do InfluxDB apenas no ambiente local. Antes de uso em rede, criar credencial restrita de escrita para o bucket `sensores` e autenticar o MQTT.
- O teste de integração publica eventos identificados, verifica persistência, repetição, mensagens inválidas e recuperação após interrupção do InfluxDB, removendo somente os pontos de teste.

## Autenticação e autorização — Etapa 3

- Foi criada uma API FastAPI local (`auth-api`), acessível somente por `127.0.0.1:8000`, integrada à rede Docker `sd-net`. O container utiliza UID não privilegiado, filesystem somente leitura e `no-new-privileges`.
- O fluxo implementado é **OAuth2 client_credentials**: autentica um cliente de serviço por HTTP Basic no endpoint `/oauth/token`; não corresponde a login de pessoas.
- O cliente recebe somente `sensores:ler`. Um escopo administrativo não pode ser emitido para esse cliente. O FastAPI declara os escopos e o fluxo `clientCredentials` no OpenAPI.
- Os JWTs são assinados com HS256 via PyJWT, com expiração de 900 segundos e validação de `iss`, `aud`, `sub`, `iat`, `nbf`, `exp`, `jti`, assinatura e escopos. O endpoint desabilita cache de tokens.
- `scripts/init_env.py` cria as credenciais em novas instalações. `scripts/init_auth_env.py` acrescenta apenas variáveis de autenticação ausentes em instalações existentes, preservando o `.env` anterior. Chave JWT com 64 bytes aleatórios, segredo de cliente com 32 bytes aleatórios, ambos codificados em hexadecimal.
- As rotas `/api/protegido` e `/api/administracao` são exemplos de controle de acesso; ainda não existe rota de consulta ao InfluxDB protegida por token.
- A versão didática não usa TLS (somente loopback), revogação, rotação automática, armazenamento persistente de clientes ou prevenção de tentativas em massa; não deve ser exposta em rede.
- A autenticação de usuários finais exigirá futuramente provedor OIDC com **Authorization Code + PKCE**. Para vários serviços, recomenda-se separar o emissor de tokens do validador usando chaves públicas/JWKS ou provedor externo.
- Este JWT não substitui o token de API do InfluxDB, a autenticação MQTT nem as credenciais do MinIO. Esses mecanismos serão tratados em suas respectivas camadas.

## Captura e publicação de fotografias — Etapa 4

- O `camera-producer` é um serviço Python 3.11 independente com Pillow, boto3 e paho-mqtt. Ele usa a rede Docker `sd-net` e inicia após Mosquitto saudável e execução bem-sucedida do `minio-init`.
- A origem padrão é a **cena sintética JPEG 640×360**; uma origem alternativa lê um JPEG/PNG de `camera-input/foto.jpg` montado somente para leitura. O diretório é ignorado pelo Git. A webcam física do Windows não foi acessada nesta etapa.
- O evento MQTT no tópico `cameras/<camera_id>/capturas` tem `event_id` UUID, `camera_id`, timestamp de captura UTC ISO 8601, bucket, chave S3, tipo MIME, SHA-256, tamanho e origem. A captura e a geração de metadados não utilizam o horário de recebimento, favorecendo correlação futura.
- A fotografia é armazenada no bucket privado `fotos`, sob `cameras/<camera_id>/<ano>/<mes>/<dia>/<uuid>.<ext>`. O produtor só publica MQTT com QoS 1 **após confirmar o upload S3**. Falhas transitórias geram retentativas com espera crescente, preservando o mesmo evento e chave.
- O serviço não expõe portas, usa UID 10001, filesystem somente leitura, `no-new-privileges` e montagem de entrada somente para leitura.
- O produtor utiliza provisoriamente as credenciais administrativas MinIO no ambiente local. Antes de uso externo, criar usuário/política S3 restritos, gerenciar segredos apropriadamente e autenticar o MQTT.
- Se o processo terminar depois do upload e antes da publicação MQTT, pode restar um objeto sem evento; não existe outbox durável. MQTT QoS 1 não garante exatamente uma vez e eventos repetidos devem ser deduplicados pelo `event_id` no futuro.
- A etapa não inclui classificação por YOLO, OCR com Tesseract, gravação dos metadados no InfluxDB nem API de correlação. Os testes verificam os bytes reais dos objetos, SHA-256, negação de acesso anônimo e persistência após reinício do MinIO. O teste integrado usa identificadores de câmera temporários e exclusivos, valida tanto a cena JPEG quanto o modo de leitura de PNG e limpa apenas seus próprios prefixos S3, sem apagar imagens do produtor principal.

## Evolução prevista

FastAPI já foi adotado no serviço de autenticação entre aplicações; login de pessoas por OIDC e a API de correlação continuam previstos. YOLO e Tesseract deverão produzir resultados associados à imagem de origem e ao timestamp de captura. Contratos de mensagens, identificadores e timestamps precisam ser definidos antes dos produtores e consumidores.

A Etapa 1 acrescenta um produtor de leituras simuladas em Python 3.11 e paho-mqtt 2.1.0, sem acesso direto ao InfluxDB. As mensagens usam UTC na origem (ISO 8601 com milissegundos), identificador único por evento e QoS 1, com reconexão exponencial. O intervalo é contado após a confirmação do envio anterior. A suavização é senoidal com ruído pequeno; números simulados não são medidas físicas reais. A função `ler_sensor()` poderá ser substituída pelo adaptador do sensor real.

O QoS 1 permite mensagens repetidas se houver falha antes da confirmação. A Etapa 2 armazena `event_id` como field para rastreabilidade e utiliza as chaves naturais da série no InfluxDB (medição + tags + timestamp) para tornar a repetição do mesmo evento idempotente. Ainda não existe deduplicação independente por UUID em diferentes timestamps. O produtor não possui fila durável para sobreviver ao encerramento do processo. Autenticação e ACLs do MQTT continuam pendentes antes de qualquer exposição em rede. A declaração acadêmica de uso de IA deverá seguir as regras da instituição.
