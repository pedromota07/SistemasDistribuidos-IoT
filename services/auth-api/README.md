# API de autenticação de serviços — Etapa 3

Este microsserviço implementa **OAuth2 client_credentials** para o ambiente local do projeto, emitindo tokens JWT assinados com HS256. Não implementa login de pessoas. O objetivo é demonstrar autenticação de serviços, validação de tokens e autorização por escopos antes de integrar uma API de consulta.

## Endpoints

| Método | Rota | Acesso |
| --- | --- | --- |
| GET | `/health` | Público, status do processo |
| POST | `/oauth/token` | HTTP Basic com credenciais do cliente e formulário `grant_type=client_credentials` |
| GET | `/api/protegido` | Bearer JWT com escopo `sensores:ler` |
| GET | `/api/administracao` | Bearer JWT com escopo `sensores:administrar` (não concedido ao cliente local) |
| GET | `/docs` | Documentação OpenAPI para estudo |

O cliente local recebe somente o escopo `sensores:ler`. A requisição de um escopo não concedido é rejeitada; o mesmo token recebe HTTP 403 ao tentar acessar uma rota administrativa. A API devolve HTTP 401 para credenciais de cliente ou tokens inválidos.

O token inclui `iss` (emissor), `aud` (público), `sub` (cliente), `iat`, `nbf`, `exp`, `jti` e `scope`. A API valida assinatura, emissor, público e validade do JWT. Tempo de expiração: 900 segundos (15 minutos). O endpoint de emissão envia `Cache-Control: no-store`.

## Iniciar

Na raiz do repositório, após gerar o `.env` para todos os serviços:

```powershell
# Para instalações anteriores às credenciais de autenticação:
python scripts/init_auth_env.py
docker compose config --quiet
docker compose up -d --build auth-api
docker compose ps
```

Na primeira instalação, `python scripts/init_env.py` já gera as credenciais dos bancos e da API. O script `init_auth_env.py` só acrescenta variáveis ausentes e não altera credenciais existentes. Ambos mantêm senhas e tokens no `.env` excluído do Git.

Acesse <http://127.0.0.1:8000/docs> para estudar os endpoints. A API está acessível somente pelo loopback do computador, embora o container participe da rede Docker `sd-net`.

## Testes

```powershell
docker compose exec -T auth-api python -m unittest discover -s tests -v
python -u scripts/test_auth_e2e.py
```

O teste HTTP solicita um token válido usando HTTP Basic, verifica o uso do token na rota protegida, testa credenciais incorretas, escopo não permitido, adulteração do JWT, ausência de token e persistência da validade após reiniciar o container. Não imprime senhas nem o JWT.

## Limitações importantes

- OAuth2 `client_credentials` autentica **aplicações**. Para pessoas, deve-se integrar posteriormente um provedor OIDC com **Authorization Code + PKCE**.
- O serviço emissor e o validador estão no mesmo processo para fins didáticos. Futuramente o validador da API de consulta poderá usar um provedor externo e chaves públicas via JWKS.
- HS256 utiliza uma chave secreta compartilhada pelo mesmo serviço. Não há endpoint de revogação, rotação automática de chave, refresh token, armazenamento de clientes ou política de rate limiting.
- As credenciais são transmitidas via HTTP Basic somente em `127.0.0.1`. **Antes de disponibilizar em uma rede**, configurar HTTPS, uma solução de identidade adequada, armazenamento seguro de segredos e monitoramento de tentativas.
- Esta etapa ainda não protege o MQTT, o console MinIO ou o InfluxDB; eles possuem mecanismos separados. A rota protegida é demonstrativa, não fornece leituras ainda.
