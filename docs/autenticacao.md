# Autenticação e autorização

A API utiliza **contas humanas no PostgreSQL** com bcrypt e JWT. Existem dois papéis: `cliente` e `administrador`.

## Usuários

- `POST /autenticacao/entrar`: recebe `nome_usuario` e `senha` e retorna JWT curto. Credenciais inválidas ou conta inativa respondem 401; há limitação de tentativas por origem.
- `GET /usuarios/eu`: consulta a conta a cada requisição; não devolve hash.
- `POST /usuarios`: somente administrador cadastra usuário.
- `PATCH /usuarios/{identificador}`: somente administrador altera papel e ativação. Mudanças incrementam a versão do token, invalidando os anteriores.
- Administrador não altera o próprio estado/papel por essa rota; não há cadastro público.
- Senha mínima: 12 caracteres; máximo bcrypt: 72 bytes UTF-8. Hash bcrypt custo 12.
- `SEGREDO_JWT_USUARIOS` é gerado no inicializador local e não aparece em Git/logs.

## Contas de serviço

O endpoint `POST /oauth/token` mantém OAuth2 client_credentials para autenticação de aplicação, separado dos JWTs humanos. Os tokens de serviço usam emissor, audiência, chave e `tipo=servico` distintos, **não autorizam rotas de usuários, sensores ou fotografias**. Não há endpoint demonstrativo de negócio nem rota de administração concedida ao cliente de serviço. Essa compatibilidade pode ser reavaliada caso algum módulo venha a consumir tokens de máquina.

## Permissões

| Recurso | Cliente | Administrador |
| --- | --- | --- |
| Consultar conta própria | Sim | Sim |
| Criar/alterar contas | Não | Sim |
| Enviar fotografia | Não | Sim |
| Consultar original/resultado | Sim | Sim |
| Consultar sensores | Somente leitura | Somente leitura |
| Acesso direto ao PostgreSQL/SeaweedFS | Não | Não |

## Segurança operacional

A API usa HTTPS somente quando configurada através de um túnel/proxy autorizado; `127.0.0.1:8000` é o desenvolvimento local. Não compartilhar tokens, `.env`, secrets ou dumps. A checagem atual de limitação de login usa o endereço percebido pelo aplicativo e deve ser reavaliada quando houver proxy confiável.
