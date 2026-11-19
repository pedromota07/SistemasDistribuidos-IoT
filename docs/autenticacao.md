# Autenticação humana e controle de acesso

Implementação e verificações locais em 18–19/11/2026. Esta é a entrega da Etapa 3 solicitada em `implementacao_autenticacao_usuarios.md`. As alterações anteriores foram preservadas na branch `feat/etapa-02-arquitetura-infra`, sem commit, merge ou push. Os documentos de diagnóstico e infraestrutura registram etapas anteriores, não o estado completo atual.

## Funcionamento e separação de responsabilidades

Autenticação responde **quem é a pessoa**; autorização decide **o que ela pode fazer**. O OAuth2 `client_credentials` existente identifica uma aplicação que conhece um segredo, não uma pessoa. Continua disponível com escopos próprios. Um administrador humano também não pode usar seu token como credencial de serviço.

```mermaid
sequenceDiagram
    participant P as Pessoa
    participant A as FastAPI auth-api
    participant B as PostgreSQL metadata-db
    P->>A: POST /autenticacao/entrar (nome_usuario, senha)
    A->>A: Limitar tentativas e normalizar login
    A->>B: SELECT parametrizado por nome_usuario
    B-->>A: Conta e hash bcrypt
    A->>A: Conferir senha e conta ativa
    A-->>P: JWT humano de curta duração
    P->>A: Requisição com Authorization Bearer
    A->>A: Validar assinatura, tipo, audiência e tempos
    A->>B: Consultar conta atual pelo UUID
    B-->>A: Estado, papel e versão do token
    A->>A: Conferir estado, versão e permissão
    A-->>P: Resposta pública ou 401/403
```

O hash é gerado no cadastro; no login, `verificar_senha()` compara a senha com o hash persistido, sem descriptografá-lo. `entrar()` em `services/auth-api/auth_service/main.py` coordena esse fluxo. `RepositorioUsuarios.obter_por_login()` em `banco_dados.py` consulta o PostgreSQL. Se a conta não existir, o código verifica um hash fictício com o mesmo custo para reduzir a diferença de trabalho entre usuários conhecidos e desconhecidos. Isso não garante tempo de resposta absolutamente constante.

`obter_usuario_atual()` em `permissoes.py` valida o JWT e volta ao banco em cada requisição protegida. `exigir_administrador()` usa o **papel atual da conta**, não somente o papel escrito no token. A API e o banco são processos separados, comunicando-se de forma síncrona pela rede Docker. Essa escolha permite revogação imediata para novas verificações, mas faz a autorização depender da disponibilidade do PostgreSQL. Uma operação que já passou pela autorização pode terminar enquanto outra requisição altera a conta; não se promete revogação retroativa de operações em andamento.

## Modelo persistente e senhas

`app.usuarios` contém `identificador` UUID, `nome_usuario` único, `senha_hash`, `papel`, `ativo`, `versao_token`, `criado_em` e `atualizado_em`. Datas são `timestamptz`. O login é normalizado com remoção de espaços nas extremidades e conversão para minúsculas; aceita 3–64 caracteres ASCII de `a-z`, `0-9`, `_`, `.` e `-`. Não é um campo de e-mail. Restrições SQL reforçam unicidade, formato e os papéis `cliente`/`administrador`.

Senhas novas exigem pelo menos 12 caracteres e no máximo **72 bytes UTF-8**, sem truncamento. O limite em bytes importa: caracteres acentuados podem consumir mais de um byte. `senhas.py` usa bcrypt 5.0.0 com custo 12 e salt aleatório por senha. O banco aceita o formato bcrypt produzido por essa política. A senha não é armazenada; o hash não aparece nos modelos públicos. Alterar futuramente a política de hash requer migração planejada, não edição da migração já aplicada.

A migração `infra/postgres/migracoes/002_criar_usuarios.sql` acrescenta a tabela e o gatilho `app.atualizar_estado_usuario`. Mudanças de estado, papel ou hash incrementam `versao_token`; o JWT traz essa versão na claim `versao`. Desativar e depois reativar a conta não restaura a validade de tokens antigos. Não há rota de troca de senha nesta entrega.

`auth_service.migracoes.aplicar_migracao()` usa transação, trava consultiva e registro da versão/checksum SHA-256 em `app.migracoes`. Repetir o mesmo arquivo é seguro; alterar o conteúdo após aplicação é recusado. A versão SQL é 002 porque a infraestrutura inicial usa 001; não corresponde à numeração da etapa. A migração não depende de scripts de inicialização de volume vazio e não modifica `infra_validation.probes`.

## Contratos implementados

| Método e rota | Entrada e autorização | Resultado |
| --- | --- | --- |
| `POST /autenticacao/entrar` | JSON `nome_usuario`, `senha`; público, com limite por IP | 200: `access_token`, `token_type`, `expires_in`; 401 para credencial incorreta ou conta inativa |
| `GET /usuarios/eu` | Bearer humano válido e conta ativa | 200 com dados públicos da própria conta |
| `POST /usuarios` | Administrador humano; JSON `nome_usuario`, `senha`, `papel` opcional (padrão `cliente`) | 201; 409 se login duplicado; cliente recebe 403 |
| `PATCH /usuarios/{identificador}` | Administrador; UUID no caminho; JSON com **ambos** `ativo` e `papel` | 200; 404 se inexistente; 409 ao alterar a própria conta; cliente recebe 403 |
| `POST /oauth/token` | Contrato legado: HTTP Basic e formulário `grant_type=client_credentials` | Token de serviço com escopo `sensores:ler` |
| `GET /api/protegido` | Token de serviço e escopo de leitura | Exemplo legado autorizado; não consulta sensores |
| `GET /api/administracao` | Token de serviço e escopo administrativo | O cliente de serviço configurado recebe 403 |

O modelo `UsuarioPublico` devolve apenas `identificador`, `nome_usuario`, `papel`, `ativo`, `criado_em`, `atualizado_em`. Nunca devolve `senha_hash` ou `versao_token`. Não há cadastro público nem exclusão de contas. Um administrador pode cadastrar outros administradores. O bloqueio de autoalteração evita desativação acidental simples; não implementa consenso entre administradores concorrentes nem recuperação de contas.

401 significa identidade ausente, inválida, expirada, de tipo inadequado, conta inativa ou token revogado. 403 significa identidade válida sem permissão. Entradas inválidas recebem 422 genérico, sem eco da senha; falhas PostgreSQL recebem 503 genérico, sem SQL ou configuração. O contrato atual de erro é `{"detail":"mensagem segura"}`; ID de correlação e códigos de erro próprios continuam futuros. `/health` verifica o processo, não a prontidão completa do banco.

## JWT e proteção mínima contra abuso

O token humano usa HS256, chave própria e audiência distinta. Claims obrigatórias: `iss`, `aud`, `sub` (UUID), `tipo=usuario`, `papel`, `versao`, `iat`, `nbf`, `exp`, `jti` (UUID). O verificador permite somente HS256, confere emissor/audiência/assinatura, validade temporal e coerência `iat <= nbf < exp`, sem tolerância temporal. A duração padrão é 15 minutos, configurável entre 1 e 30.

Tokens legados agora incluem e exigem `tipo=servico`. **Tokens de serviço emitidos antes desta mudança devem ser emitidos novamente** por `/oauth/token`. Rotas, credenciais e escopos legados foram preservados; houve endurecimento deliberado do contrato de token. Chaves e audiências iguais entre as duas identidades fazem a inicialização falhar.

`LimitadorTentativas` permite 10 requisições de login por IP a cada janela de 60 segundos, incluindo tentativas bem-sucedidas. Retorna 429 com `Retry-After: 60`; guarda no máximo 4096 origens, recusando novas origens se a capacidade estiver ocupada. Usa memória e trava por processo. Reiniciar o processo zera contadores; múltiplas réplicas não compartilham o limite. NAT pode agrupar pessoas no mesmo IP. Uvicorn inicia com `--no-proxy-headers`, evitando confiar em IP encaminhado pelo cliente. A futura introdução de Nginx exige rever proxy confiável e limitação distribuída. O OAuth2 legado não ganhou um limitador nesta etapa.

## Docker, migração e primeiro administrador

`auth-api` está no perfil `infra-v2`, participa de `sd-net` e `infra-v2-net`, depende de `metadata-db` saudável e publica somente `127.0.0.1:8000`. PostgreSQL e SeaweedFS continuam nos contêineres/volumes anteriores; PostgreSQL não publica 5432. A API recebe somente a senha operacional `metadata_app_password` e o segredo humano `segredo_jwt_usuarios`, além das variáveis legadas de OAuth2. Ela não recebe senha administrativa PostgreSQL nem credenciais S3.

`metadata_app` não é superusuário, não cria bancos/papéis/schema e não exclui usuários. Recebe `SELECT`, `INSERT` e `UPDATE` apenas de `ativo`/`papel` em `app.usuarios`. As permissões anteriores de prova permanecem. O serviço pontual `migracao-usuarios` recebe a credencial administrativa; `validacao-usuarios` também a recebe exclusivamente para criar seu banco de testes. Ambos pertencem ao perfil `tools` e não são servidores públicos.

Parâmetros novos: `SEGREDO_JWT_USUARIOS` (gerado no `.env` e materializado no arquivo ignorado `.secrets/segredo-jwt-usuarios`), `HOST_BANCO_METADADOS`, `NOME_BANCO_METADADOS`, `EMISSOR_JWT_USUARIOS`, `AUDIENCIA_JWT_USUARIOS`, `TEMPO_EXPIRACAO_TOKEN_MINUTOS`. O gerador preserva valores existentes; não é rotação de segredos. Nunca publique a saída de `docker compose config` sem `--quiet`, `.env`, `.secrets`, JWT ou hashes.

Na raiz do repositório, PowerShell:

```powershell
git status --short --branch
python -B scripts/inicializar_ambiente_local.py
docker compose --profile infra-v2 --profile tools config --quiet
docker compose --profile infra-v2 up -d --no-deps --no-recreate metadata-db seaweedfs
docker compose --profile infra-v2 --profile tools build auth-api migracao-usuarios infra-validation validacao-usuarios
$nomeMigracao = 'migracao-usuarios-' + [guid]::NewGuid().ToString('N')
docker compose --profile tools run --no-deps --name $nomeMigracao migracao-usuarios
docker compose --profile infra-v2 up -d --no-deps --no-recreate auth-api
docker compose --profile infra-v2 ps -a
python -B scripts/criar_administrador.py
```

O último comando deve ser executado em terminal interativo: solicita login e senha duas vezes, sem eco. Não digite senha como argumento do comando. Ele envia os dados pela entrada padrão ao processo pontual da API; não grava senha em arquivo nem registra seu conteúdo. O cadastro do primeiro administrador usa transação e trava consultiva; se já existir administrador, inclusive inativo, recusa uma segunda inicialização. Não existe senha padrão. Para novos usuários, faça login em `/autenticacao/entrar` e utilize as rotas administrativas documentadas em `http://127.0.0.1:8000/docs`; mantenha o token apenas na sessão local, sem copiá-lo para relatórios.

`--no-recreate` preserva contêineres existentes e **não aplica uma imagem nova a um contêiner antigo**. Nesta execução não havia contêiner `auth-api`, e ele foi criado. Em instalações com API antiga já ativa, a substituição deve ser tratada separadamente e conscientemente; não recrie armazenamentos para atualizar código. Os exemplos não removem contêineres encerrados nem volumes.

## Testes executados e evidências

Runtime das suítes: Python 3.11.18 em contêiner; PostgreSQL 17.12 real. Pacotes diretos e transitivos do runner fixados em `infra/validation/constraints.txt`, com `pip check` no build. O host usa Python 3.14.3 somente para orquestração. Reproduzir:

```powershell
$nomeTeste = 'testes-autenticacao-' + [guid]::NewGuid().ToString('N')
docker compose --profile tools run --no-deps --name $nomeTeste infra-validation
python -B scripts/validar_autenticacao.py
docker compose config --quiet
docker compose --profile infra-v2 --profile tools config --quiet
Invoke-RestMethod http://127.0.0.1:8000/health
```

O teste integrado cria um banco `teste_usuarios_<uuid>` **dentro do PostgreSQL local de desenvolvimento**, com contas sintéticas e senhas aleatórias apenas em memória. O banco e o contêiner são mantidos. Não popula `agricultura.app.usuarios`, não usa o InfluxDB do professor e não apaga a prova anterior. A evidência estruturada vai para `.local/validacao-autenticacao-<uuid>.json`, ignorada pelo Git. Cada execução aumenta o uso de armazenamento; não há limpeza automática.

| Verificação observada | Resultado |
| --- | --- |
| Unidades da raiz | 22 aprovadas |
| Unidades da API, incluindo OAuth2 legado | 29 aprovadas |
| Unidades da câmera | 8 aprovadas |
| Total unitário | **59 aprovadas**, incluindo as 40 anteriores |
| Integração com PostgreSQL real | **8 aprovadas**, totalizando **67 testes automatizados** |
| Migração na base de uso `agricultura` | Aplicada; segunda execução reconheceu checksum, sem reaplicar; prova anterior preservada |
| Estado da base de uso após migração | Zero usuários; criação do primeiro administrador fica para o operador escolher sua senha |
| HTTP real em `127.0.0.1:8000` | Saúde 200; identidade sem token 401; OpenAPI com quatro rotas humanas; OAuth2 200; rota de leitura de serviço 200; administração de serviço 403; token de serviço em rota humana 401 |
| Compose | Validação silenciosa aprovada, com e sem os perfis explícitos |
| Build e dependências fixadas | Quatro imagens reconstruídas; `pip check` aprovado; 59 unidades novamente aprovadas em `testes-autenticacao-dependencias` |
| Verificação estática final | 43 arquivos Python compatíveis com sintaxe 3.11; `git diff --check` aprovado; links locais válidos e nenhum valor secreto real encontrado nos arquivos publicáveis inspecionados |
| Isolamento PostgreSQL | Porta `5432/tcp` sem publicação no host; credencial operacional limitada verificada |
| Continuidade S3/PostgreSQL | `prova-preservada-autenticacao`: leitura do PNG anterior de 77 bytes com mesmo SHA-256 e mesma linha SQL; negativas anônimas/restritas 403; dados mantidos |

As oito integrações cobrem migração/reexecução/checksum, preservação, bootstrap e duplicação, unicidade/normalização/persistência/hash, login de ambos os papéis, criação administrativa 201, negação ao cliente 403, desativação/reativação, mudança de papel, privilégios SQL e constraints. Usam FastAPI `TestClient` (HTTP ASGI dentro do processo) com **banco real**. Não equivalem a um teste de login humano pela porta TCP do contêiner de uso. As unidades adicionais cobrem senha incorreta/limite UTF-8, JWT adulterado/expirado/tipo/audiência/emissor/tempos incorretos, ausência de token, acesso cruzado humano/serviço, respostas sem segredos, duplicação, limitação e falha de banco.

Evidência da execução integrada aprovada: `.local/validacao-autenticacao-c84122d92ff242b496f91e6190ad090b.json`; banco retido `teste_usuarios_2a4d225bafab4049803b1e8ba98ea2cc`. O contêiner `testes-autenticacao-correcao` registra as 59 unidades aprovadas. Uma execução anterior encontrou uma configuração ausente no teste de regressão legado; o isolamento dessa configuração no teste foi corrigido e a suíte completa passou. Nenhum resultado de falha foi contado como aprovação.

Os três serviços `auth-api`, `metadata-db` e `seaweedfs` estavam saudáveis na verificação final. O Compose avisa sobre contêineres pontuais encerrados; são provas preservadas deliberadamente, não foram removidos com `--remove-orphans`. A checagem textual de segredos cobre valores locais conhecidos, não equivale a uma auditoria completa de segurança.

O bootstrap de domínio foi exercitado com PostgreSQL real, e a recusa de entrada não interativa foi testada. A digitação manual de senha no terminal do operador ainda não foi realizada. Não foram testados carga, alta disponibilidade, queda de rede durante transações, recuperação de desastre nem um proxy externo. Starlette emitiu aviso de descontinuação do transporte `TestClient` baseado em HTTPX; os testes passaram, mas a ferramenta de testes precisará ser revista em atualização futura.

## Arquivos e motivos das mudanças

| Criados | Responsabilidade |
| --- | --- |
| `services/auth-api/auth_service/usuarios.py` | Modelos de entrada/saída, login e erros de domínio |
| `services/auth-api/auth_service/senhas.py` | Hash e verificação bcrypt |
| `services/auth-api/auth_service/banco_dados.py` | Repositório e conexão PostgreSQL parametrizada |
| `services/auth-api/auth_service/permissoes.py` | Identidade atual e exigência de administrador |
| `services/auth-api/auth_service/limitacao.py` | Proteção mínima de login por origem |
| `services/auth-api/auth_service/migracoes.py` | Aplicação transacional e controle de checksum |
| `services/auth-api/auth_service/administracao.py` | Bootstrap local de administrador |
| `infra/postgres/migracoes/002_criar_usuarios.sql` | Modelo persistente, gatilho de revogação e privilégios |
| `services/auth-api/tests/test_autenticacao.py` | Casos humanos, permissões e regressão HTTP legada |
| `tests/test_administracao_local.py` | Entrada segura no comando local |
| `infra/validation/test_integracao_usuarios.py` | Integração em banco isolado real |
| `scripts/criar_administrador.py` | Entrada interativa sem eco e sem senha em argumentos |
| `scripts/validar_autenticacao.py` | Orquestração e evidências dos testes integrados |
| `docs/autenticacao.md` | Contrato, operação, evidências e limitações desta entrega |

Arquivos existentes alterados: `auth_service/main.py` e `tokens.py` (fluxo humano junto ao legado), `services/auth-api/requirements.txt` e `Dockerfile` (bcrypt/psycopg e política de proxy), `docker-compose.yml` (rede, segredos, perfis e comandos pontuais), `.env.example`, `scripts/init_env.py` e o inicializador renomeado (novo segredo sem substituir anteriores), `infra/validation/Dockerfile`, `requirements.txt`, `constraints.txt` (runner de testes), `.gitattributes` (finais de linha LF para SQL, preservando checksum entre plataformas), testes de configuração/importações afetados pelas renomeações e os READMEs/documentos de contratos, arquitetura e decisões. As alterações de sensor e infraestrutura anteriores a esta entrega foram preservadas.

Renomeações solicitadas, sem cópias paralelas; arquivos eram locais não rastreados. Referências e imports foram ajustados. Os nomes anteriores abaixo são apenas registro histórico:

| Anterior | Atual |
| --- | --- |
| `scripts/init_etapa02_env.py` | `scripts/inicializar_ambiente_local.py` |
| `scripts/validate_etapa02.py` | `scripts/validar_infraestrutura.py` |
| `scripts/test_etapa02_storage.py` | `scripts/testar_armazenamento.py` |
| `scripts/run_unit_tests.py` | `scripts/executar_testes_unitarios.py` |
| `tests/test_etapa02_config.py` | `tests/test_configuracao_infraestrutura.py` |
| `docs/etapa_01_diagnostico_local.md` | `docs/diagnostico_repositorio.md` |
| `docs/etapa_02_relatorio.md` | `docs/relatorio_infraestrutura.md` |
| `docs/adr/0001-infraestrutura-etapa02.md` | `docs/adr/0001-infraestrutura.md` |

## Aceitação e limites

Os testes comprovaram autenticação de administrador/cliente, 403 para cliente na criação restrita, 201 para administrador, 401 para tokens inválidos ou de outro tipo, persistência entre conexões e regressão das 40 unidades anteriores. Migração aplicada sobre volume existente e reexecutada sem perda de dados. O cadastro real do operador é um passo local interativo pendente, não uma conta pré-configurada.

Continuam ausentes: TLS/Nginx, MFA, refresh token, logout individual por `jti`, recuperação/troca de senha, auditoria persistente, rotação automatizada de chaves, limites distribuídos e pool de conexões. O PostgreSQL é único, e cada operação abre conexão própria. Senhas/segredos locais permanecem em arquivos ignorados pelo Git; isso não bloqueia a sincronização do OneDrive nem equivale a um cofre de produção. HS256 mantém o segredo de emissão e validação na API, apropriado somente ao escopo local atual.

Não foram implementados acesso ao InfluxDB do professor, upload HTTP de imagens, EXIF, worker YOLOv8/Tesseract, consulta integrada por período, Nginx, Bruno ou painel. SeaweedFS permanece infraestrutura já testada; câmera/MinIO e telemetria legados não foram migrados. A entrega termina na autenticação.

Referências: [bcrypt oficial: uso e limite de 72 bytes](https://github.com/pyca/bcrypt); [FastAPI: substituição de dependências em testes](https://fastapi.tiangolo.com/advanced/testing-dependencies/). O uso de substituições nos testes unitários não é apresentado como comprovação de persistência; essa evidência vem da suíte PostgreSQL real.
