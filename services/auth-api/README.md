# API de autenticação de pessoas e serviços

A FastAPI existente agora implementa login humano com PostgreSQL/bcrypt e mantém
OAuth2 `client_credentials` para aplicações. Os dois fluxos usam JWT HS256 com
chaves, audiências e tipos distintos. O [documento de autenticação](../../docs/autenticacao.md)
explica o fluxo, os arquivos, a migração e todos os resultados observados.

## Endpoints

| Método | Rota | Acesso |
| --- | --- | --- |
| GET | `/health` | Público; saúde do processo, não prontidão completa do banco |
| POST | `/autenticacao/entrar` | JSON `nome_usuario` e `senha`, com limite por IP |
| GET | `/usuarios/eu` | Bearer humano; dados públicos da própria conta |
| POST | `/usuarios` | Administrador humano cria cliente ou administrador |
| PATCH | `/usuarios/{identificador}` | Administrador altera `ativo` e `papel` de outra conta |
| POST | `/oauth/token` | HTTP Basic com credenciais de aplicação e formulário `grant_type=client_credentials` |
| GET | `/api/protegido` | JWT de serviço com escopo `sensores:ler` |
| GET | `/api/administracao` | JWT de serviço com escopo `sensores:administrar`, não concedido ao cliente local |
| GET | `/docs` | Documentação OpenAPI para estudo |

Identidade humana não substitui identidade de aplicação. O cliente de serviço
recebe somente `sensores:ler`, e sua tentativa de administração resulta em 403.
A rota demonstrativa não consulta sensores. Pessoa sem token válido recebe 401;
cliente humano autenticado recebe 403 ao tentar criar ou alterar contas.

O token de serviço exige `tipo=servico`, além das claims legadas de emissor,
audiência, sujeito, tempos, identificador e escopo. Tokens antigos sem tipo
precisam ser reemitidos. O token humano usa `tipo=usuario`, UUID, papel e versão,
com estado atual consultado no PostgreSQL. O prazo padrão de ambos é 15 minutos;
os endpoints de emissão enviam `Cache-Control: no-store`.

## Iniciar no PowerShell

Na raiz, com Docker Desktop disponível:

```powershell
python -B scripts/inicializar_ambiente_local.py
docker compose --profile infra-v2 --profile tools config --quiet
docker compose --profile infra-v2 up -d --no-deps --no-recreate metadata-db seaweedfs
docker compose --profile infra-v2 --profile tools build auth-api migracao-usuarios infra-validation validacao-usuarios
$nomeMigracao = 'migracao-usuarios-' + [guid]::NewGuid().ToString('N')
docker compose --profile tools run --no-deps --name $nomeMigracao migracao-usuarios
docker compose --profile infra-v2 up -d --no-deps --no-recreate auth-api
python -B scripts/criar_administrador.py
```

O inicializador acrescenta configuração ausente e materializa segredos sem trocar
valores existentes. O último comando exige terminal interativo e solicita senha
sem eco. Recusa um segundo bootstrap de administrador; não há senha padrão.
`--no-recreate` preserva contêineres e não atualiza uma API antiga já existente:
planeje a substituição separadamente nesse caso. Não recrie armazenamentos para
atualizar o código. Contêineres encerrados e volumes são mantidos.

A API publica somente `127.0.0.1:8000`, participa de `sd-net`/`infra-v2-net`
e pertence ao perfil `infra-v2`. PostgreSQL não publica porta no host. A conta
operacional da API não é superusuário; a senha de migração não é entregue à API.
Acesse `http://127.0.0.1:8000/docs` para explorar os contratos sem registrar
senha ou JWT em relatórios, histórico de comandos ou arquivos compartilhados.

## Testes

```powershell
$nomeTeste = 'testes-autenticacao-' + [guid]::NewGuid().ToString('N')
docker compose --profile tools run --no-deps --name $nomeTeste infra-validation
python -B scripts/validar_autenticacao.py
```

Foram aprovadas 59 unidades (29 da API) e oito integrações PostgreSQL, incluindo
regressões do OAuth2. HTTPX pertence ao runner de testes, não à imagem de produção.
A integração usa TestClient ASGI e banco real separado, mantido como prova;
não é um login humano pela porta TCP da API de uso. As verificações TCP reais
incluíram saúde, OAuth2, permissões legadas e rejeição de token de serviço nas
rotas humanas. O E2E legado reinicia a API e não foi executado nesta entrega.

## Limitações

O limite humano de 10 logins por IP/60 segundos está em memória, por processo;
o OAuth2 legado não recebeu limitador. Uvicorn não confia automaticamente em
cabeçalhos de proxy. A futura introdução de Nginx exige revisar essa política.
Contas humanas têm revogação por versão/estado; não há logout individual,
refresh token, MFA, recuperação de senha ou rotação automática de chave.
HS256 mantém o segredo de emissão/validação no mesmo serviço. O banco é uma
dependência síncrona e não há pool de conexões ou alta disponibilidade.

HTTP é restrito a loopback; HTTPS e gestão de segredos de produção não estão
implementados. OIDC com Authorization Code + PKCE pode ser avaliado futuramente,
mas não é um serviço existente. Este login não protege MQTT, consoles legados ou
InfluxDB, que possuem fronteiras próprias. Consulta ao professor, upload, EXIF,
YOLO/Tesseract, Nginx e painel continuam fora desta entrega.
