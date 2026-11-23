# API HTTP — autenticação humana e fotografias

FastAPI em `services/auth-api/auth_service`. O PostgreSQL guarda usuários, estados, referências de objetos e análises; SeaweedFS guarda os bytes originais. O worker YOLO/Tesseract é separado.

## Endpoints

| Rota | Função |
| --- | --- |
| `POST /autenticacao/entrar` | Login humano |
| `GET /usuarios/eu` | Conta atual |
| `POST /usuarios` e `PATCH /usuarios/{identificador}` | Administração de contas |
| `POST /api/fotografias` | Upload de administrador |
| `GET /api/fotografias/{foto_id}` | Metadados |
| `GET /api/fotografias/{foto_id}/arquivo` | Original com validação de integridade |
| `GET /api/fotografias/{foto_id}/analise` | Resultado persistido da IA |
| `GET /api/sensores/leituras` | Consulta somente leitura por intervalo |
| `POST /oauth/token` | Token separado de serviço, sem rotas de negócio próprias |

A rota `/health` confirma somente o processo HTTP. Um `200` não garante disponibilidade do banco e do armazenamento.

## Execução local

```powershell
python -B scripts/inicializar_ambiente_local.py
docker compose --profile infra-v2 --profile tools config --quiet
docker compose --profile infra-v2 up -d --wait metadata-db seaweedfs
```

As migrações SQL devem ser executadas somente após inventário e backup quando houver dados existentes. Para um banco de teste preparado:

```powershell
docker compose --profile tools run --rm --no-deps migracao-usuarios
docker compose --profile infra-v2 up -d --build --no-deps auth-api
```

Swagger: http://127.0.0.1:8000/docs. Para o primeiro administrador, usar `python -B scripts/criar_administrador.py` interativamente.

## Controles

- JWT humano verificado contra conta ativa e versão do token no banco.
- Papéis `cliente` e `administrador`; upload só administrador.
- Leitura de objetos por `VersionId` em uploads protegidos, conferindo SHA-256.
- Proibição de devolver segredos e caminhos internos.
- Limitação por IP no login; revisar quando o serviço estiver atrás de proxy confiável.
- InfluxDB do professor ainda sem conexão real; endpoint retorna indisponibilidade.

Consulte [contratos](../../docs/contratos.md), [autenticação](../../docs/autenticacao.md) e [armazenamento](../../docs/operacao_armazenamento.md).
