# Sistema Distribuído de Monitoramento IoT

Projeto acadêmico colaborativo para integrar leituras de sensores, fotografias e resultados de análise por horário. A infraestrutura local das etapas 0A e 0B está implementada e testada. Os serviços de aplicação ainda não foram desenvolvidos.

## Arquitetura atual

Os serviços compartilham a rede Docker `sd-net` (bridge). Cada integrante executa sua própria instalação e utiliza seu próprio `.env`.

| Serviço | Função | Acesso no computador |
| --- | --- | --- |
| Mosquitto | Broker MQTT para publicação e assinatura | `127.0.0.1:1883` |
| InfluxDB OSS 2.7.12 | Séries temporais; bucket `sensores` | <http://127.0.0.1:8086> |
| MinIO | Objetos S3; bucket privado `fotos` | API: <http://127.0.0.1:9000> |
| Console MinIO | Administração e navegação pelos objetos | <http://127.0.0.1:9001> |
| `minio-init` | Cria `fotos` e remove permissões anônimas | Executa uma vez e termina com código 0 |

Na rede Docker, os futuros serviços utilizarão `mosquitto:1883`, `influxdb:8086` e `minio:9000`. Por enquanto, não há ligação automática entre MQTT e os bancos: somente a infraestrutura está disponível.

Os volumes nomeados são `mosquitto_data`, `influxdb_data`, `influxdb_config` e `minio_data`. O Compose acrescenta o nome do projeto aos recursos. Leituras futuras serão armazenadas com timestamps UTC; o teste atual utiliza epoch em nanossegundos.

## Pré-requisitos

- Docker Desktop em execução, com containers Linux e Docker Compose v2 ou superior.
- Python 3.10+ para gerar a configuração e executar os testes; os scripts usam somente a biblioteca padrão.
- Acesso ao Docker Hub e ao GitHub Container Registry (GHCR) para baixar as imagens.
- Portas locais 1883, 8086, 9000 e 9001 disponíveis.

O MinIO usa uma imagem comunitária, fixada por versão e digest. As versões efetivamente verificadas, a origem e as limitações estão em [docs/decisoes.md](docs/decisoes.md).

## Configuração local

Execute na raiz do repositório:

```powershell
python scripts/init_env.py
git check-ignore .env
docker compose config --quiet
```

O gerador lê `.env.example` e cria `.env` com senhas aleatórias de 256 bits e token de 512 bits, sem exibi-los. Se `.env` já existir, ele termina sem sobrescrever o arquivo. A execução que concluiu a etapa já corrigiu o `.env` local; não é necessário gerá-lo novamente nessa instalação.

| Variável | Finalidade |
| --- | --- |
| `INFLUXDB_USERNAME` | Usuário administrativo criado na inicialização |
| `INFLUXDB_PASSWORD` | Senha local desse usuário |
| `INFLUXDB_ADMIN_TOKEN` | Token administrativo para a API do InfluxDB |
| `INFLUXDB_ORG` | Organização à qual pertence o bucket `sensores` |
| `MINIO_ROOT_USER` | Usuário administrativo do MinIO |
| `MINIO_ROOT_PASSWORD` | Senha local do MinIO |

Todos são obrigatórios. Ajuste os nomes de usuário e a organização antes do primeiro início, se necessário. Use o gerador para senhas sem caracteres que exigiriam codificação na URL usada pelo cliente `mc`. Não use os valores demonstrativos das senhas e do token de `.env.example`.

As variáveis de setup do InfluxDB são aplicadas apenas quando o volume está vazio. Alterar `.env` depois não altera usuários, token, organização ou bucket existentes: mudanças devem ser realizadas no próprio InfluxDB. Mantenha o `.env` correspondente aos volumes e não o regenere para tentar recuperar acesso.

O `.env` fica excluído do Git. Não publique seu conteúdo nem a saída de `docker compose config` sem `--quiet`, pois essa saída inclui os valores resolvidos. Usuários com acesso ao Docker local podem inspecionar variáveis dos containers; esta configuração é destinada ao desenvolvimento local.

## Iniciar, acessar e encerrar

```powershell
docker compose config --quiet
docker compose up -d
docker compose ps -a
```

Após a inicialização, InfluxDB e MinIO devem apresentar `healthy`, Mosquitto deve estar em execução, e `minio-init` deve terminar com código 0. O helper aguarda o healthcheck do MinIO, cria `fotos` se necessário e aplica a política privada. Sua execução pode ser repetida sem apagar o bucket ou seus objetos:

```powershell
docker compose run --rm --no-deps minio-init
```

No InfluxDB, entre com `INFLUXDB_USERNAME` e `INFLUXDB_PASSWORD` e confira o bucket `sensores` na organização configurada. No console MinIO, use `MINIO_ROOT_USER` e `MINIO_ROOT_PASSWORD` e confira `fotos`. Leia esses valores somente no `.env` local.

Para parar temporariamente ou encerrar os containers preservando os volumes:

```powershell
docker compose stop
# Ou, para remover os containers e a rede do Compose, mantendo os dados:
docker compose down
```

Para iniciar novamente, use `docker compose up -d`. Não acrescente `-v` ao encerramento: isso removeria os volumes e seus dados. Volumes persistentes não substituem backups e não oferecem redundância entre máquinas.

## Validar MQTT manualmente

No primeiro terminal, deixe a assinatura aguardando:

```powershell
docker compose exec mosquitto mosquitto_sub -h localhost -t teste/sd
```

No segundo terminal:

```powershell
docker compose exec mosquitto mosquitto_pub -h localhost -t teste/sd -m validacao
```

O primeiro terminal deve receber `validacao`. Use `Ctrl+C` para encerrar a assinatura.

## Testar buckets, acesso privado e persistência

Com os serviços iniciados:

```powershell
python -u scripts/test_infra.py --persistence
```

O teste valida a configuração, o estado dos serviços, os healthchecks do InfluxDB e do MinIO, a saída do helper, a rede compartilhada, os volumes e os vínculos de portas em loopback. Em seguida:

1. Publica e recebe uma mensagem MQTT com QoS 1.
2. Consulta a saúde HTTP do InfluxDB e lista `sensores` com autenticação na organização configurada.
3. Acessa a API e o console do MinIO, confirma `fotos` e sua política privada.
4. Grava e consulta um ponto com timestamp UTC e um objeto de teste com identificador exclusivo.
5. Confirma HTTP 403 para listagem, leitura e escrita anônimas no bucket.
6. Executa `minio-init` duas vezes e confirma que o objeto continua intacto.
7. Reinicia Mosquitto, InfluxDB e MinIO, sem remover volumes, e lê o mesmo ponto e o mesmo objeto. Confere novamente MQTT e o bloqueio da leitura anônima.
8. Remove somente o ponto e o objeto criados pela execução.

Sem `--persistence`, o teste não reinicia containers e informa que a persistência não foi exercitada. Em caso de falha, termina com código diferente de zero; os dados de teste podem permanecer identificados pelo ID impresso para investigação. O script não imprime senhas ou tokens. Se uma variável do terminal divergir do `.env`, ele interrompe o teste para evitar validar a instalação errada.

Confira também os logs localmente, sem compartilhar credenciais ou dumps de configuração:

```powershell
docker compose logs --tail 100 mosquitto influxdb minio minio-init
```

## Validação da Etapa 0B

Em 16/11/2026 foram executados com sucesso: validação do Compose; inicialização; healthchecks; publicação/assinatura MQTT antes e depois do reinício; endpoints HTTP; existência dos dois buckets; gravação e leitura autenticadas; negação de acesso anônimo; inicialização idempotente; persistência após reiniciar os três containers. Os dados exclusivos do teste foram removidos após a validação.

Os logs não apresentaram falhas operacionais relevantes. Foram observados o aviso de implantação MinIO com um único disco/nó, sem alta disponibilidade, e o aviso de argumento interno `nats-port` descontinuado no InfluxDB. Ambos estão registrados em [docs/decisoes.md](docs/decisoes.md).

## Segurança e próximos passos

Todas as portas publicadas ficam em `127.0.0.1`. O MQTT mantém a configuração anônima local da Etapa 0A; autenticação e ACLs deverão ser tratadas antes de uso em rede. O bucket `fotos` não permite acesso público. As credenciais administrativas dos bancos servem para configuração local; futuras aplicações deverão receber permissões apropriadas ao seu papel.

Concluído: infraestrutura MQTT, InfluxDB e MinIO com persistência, configuração local e testes. Pendentes: sensor simulado, ingestão MQTT, autenticação OAuth2/JWT, API de correlação, câmera, YOLO/Tesseract, dashboard, frontend e CI/CD. Esses componentes não fazem parte da Etapa 0B.
