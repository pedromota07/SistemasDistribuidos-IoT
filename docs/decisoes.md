# Decisões de arquitetura

- Projeto de Sistemas Distribuídos organizado em microsserviços independentes.
- Ambiente inicial de execução: Docker Compose em rede isolada.
- MQTT com Mosquitto para comunicação assíncrona.
- Porta MQTT do host limitada a `127.0.0.1` durante o desenvolvimento.
- Persistência do broker em volume Docker.
- Configuração anônima do MQTT é temporária, restrita a testes locais; a autenticação será exigida antes de qualquer exposição externa.
- InfluxDB será utilizado para séries temporais e MinIO para objetos de imagem.
- FastAPI servirá às rotas de consulta e à integração com um provedor de autenticação OAuth2/OIDC.
- Resultados do YOLO e Tesseract serão associados à imagem de origem e ao timestamp da captura.
- Contratos de mensagens e timestamps serão definidos antes de desenvolver produtores e consumidores.
- Mudanças devem ser verificadas com testes antes da integração em Git.
