# Sistema Distribuído de Monitoramento IoT

Projeto acadêmico de Sistemas Distribuídos para ingestão de leituras de sensores, armazenamento de imagens e consulta correlacionada por horário.

## Arquitetura

O sistema será desenvolvido em módulos independentes:
- **Mosquitto (MQTT):** comunicação assíncrona por publicação e assinatura.
- **InfluxDB:** séries temporais de sensores.
- **MinIO:** armazenamento de fotografias.
- **FastAPI:** microsserviços de ingestão, autenticação e consulta.
- **YOLO e Tesseract:** detecção de objetos e reconhecimento de texto em imagens.

**Estado atual:** apenas o broker MQTT está implementado. Os demais componentes serão incluídos nas próximas etapas.

## Pré-requisitos

- Docker Desktop em execução com containers Linux.
- Docker Compose disponível no terminal.

## Executar o broker MQTT

No terminal, a partir da raiz do projeto:

```powershell
docker compose config
docker compose up -d mosquitto
docker compose ps
```

Para testar publicação e assinatura, abra dois terminais.

Terminal 1:

```powershell
docker compose exec mosquitto mosquitto_sub -h localhost -t teste/sd
```

Terminal 2:

```powershell
docker compose exec mosquitto mosquitto_pub -h localhost -t teste/sd -m ola
```

A mensagem `ola` deve aparecer no primeiro terminal.

Para parar os serviços sem apagar os volumes:

```powershell
docker compose down
```

## Segurança

O Mosquitto permite conexões anônimas **somente na configuração local de desenvolvimento**. A porta do host está vinculada a `127.0.0.1`. Antes de uso em rede ou ambiente compartilhado, serão configuradas autenticação e ACLs de tópicos.

Não versionar credenciais, arquivos `.env`, volumes, chaves privadas ou dados sensíveis.

## Verificações concluídas

- `docker compose config --quiet`: configuração válida.
- Docker Engine 29.5.3 disponível na verificação de 16/11/2026.
- Container Mosquitto iniciado.
- Mensagem `ola` enviada e recebida em `teste/sd`.

## Próximos módulos

1. InfluxDB e MinIO, com volumes persistentes e configuração local.
2. Publicação de leituras simuladas de sensores.
3. Ingestão MQTT no banco de séries temporais.
4. Autenticação e endpoints de consulta.
5. Captura de fotos, visão computacional e correlação temporal.

A documentação será atualizada conforme cada componente for implementado e testado.
