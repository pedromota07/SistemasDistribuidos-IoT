# Publicação de código e implantação da equipe

## Código versus ambiente

O GitHub compartilha arquivos de fonte e testes. `git pull` não aplica migrações, não reconstrói imagens Docker, não cria buckets nem transfere contas, fotografias, volumes ou segredos.

A arquitetura validada em laboratório é FastAPI, PostgreSQL, SeaweedFS, InfluxDB, simulador direto, YOLO/Tesseract e interface web. As mudanças são revisadas em pull requests, preservando a `main` até o merge.

## Acesso compartilhado à API

1. O anfitrião confirma `/health` e `/docs` na API local e informa a URL HTTPS privada da implantação à equipe. É preciso manter o computador e o serviço disponíveis enquanto a equipe usa a API.
2. Com Tailscale, o integrante aceita o acesso concedido pelo anfitrião, conecta o cliente e abre `/docs` na URL recebida. Se a equipe usar Microsoft Dev Tunnels, o anfitrião autentica a CLI com a conta GitHub autorizada e executa `python -B scripts/compartilhar_api.py`. O integrante usa a conta GitHub autorizada pelo túnel. [Script de compartilhamento](../scripts/compartilhar_api.py).
3. Com o Swagger aberto, use a conta da API criada nesse ambiente, chame `POST /autenticacao/entrar` e informe o JWT em **Authorize**. Se houver bloqueio antes de abrir o Swagger, confira o acesso à rede ou ao túnel. Se a API responder `401` no login, confira a conta ou as credenciais com o administrador.

Para usar o site, abra a raiz da URL privada publicada pelo anfitrião e entre com sua conta da API. O painel encaminha as consultas à API do mesmo projeto Docker. O PostgreSQL e o SeaweedFS ficam na rede do Compose. [Publicação da interface no Tailscale](interface_web.md#publicar-o-site-na-rede-privada) · [Contrato da API](contratos.md#integração-da-interface).

## Atualização segura em outro computador

Com o working tree limpo, faça `git fetch origin`, revise as branches/PRs relevantes e só então use `git pull --ff-only` na branch que foi integrada. Nunca resolva divergência descartando alterações de outro integrante.

Antes de atualizar uma implantação com dados:

1. Inventarie fotografias, versões, tarefas, usuários, contêineres e volumes no **computador anfitrião**.
2. Confirme capacidade e número de slots do SeaweedFS para versões e retenção.
3. Faça backup consistente de PostgreSQL e armazenamento e **restaure em um ambiente independente**.
4. Documente as imagens/versões que poderão ser retomadas; não retorne a uma API que ignora `VersionId` depois de gravar fotos protegidas.
5. Defina janela de manutenção, bucket protegido, política e retenção com os integrantes.
6. Faça migração aditiva, crie/verifique o bucket, configure credenciais limitadas e recrie somente os contêineres necessários.
7. Valide login, envio de uma fotografia sintética, VersionId, arquivo original, SHA-256 e resultado da IA.
8. Valide a captura pelo navegador e a consulta dos sensores. No host do InfluxDB, configure o token restrito e execute o simulador direto.

Nenhuma etapa acima deve rodar automaticamente por `git pull`. O código não copia retroativamente objetos de armazenamentos anteriores; confira o [guia do armazenamento](operacao_armazenamento.md).

## Roteiro de demonstração

No notebook que será usado na apresentação, confirme a versão integrada, os serviços saudáveis e a conectividade com a origem de sensores. Execute a validação automatizada com `python -B scripts/validar_interface.py --sensores-reais` quando houver ambiente local completo. Em seguida, abra o site, entre como administrador e:

1. Confira temperatura (°C), umidade relativa (%) e pressão (hPa), com leituras recentes.
2. Capture uma fotografia de um recipiente com inscrição usando a câmera física e acompanhe o envio.
3. Aguarde o processamento assíncrono e abra o resultado com caixas e OCR, quando houver detecção válida.
4. Confira o horário de captura, a associação ambiental e o histórico. Ausência de leitura deve aparecer explicitamente.
5. Demonstre o perfil cliente e a restrição de envio. Não exponha credenciais, tokens nem imagens privadas.

Se a origem do professor ainda não estiver disponível, identifique as leituras como simuladas, sem apresentá-las como medições físicas.

## Segurança

Nunca subir `.env`, `.secrets`, tokens, dumps, fotografias reais ou arquivos `.local` ao Git. Não usar `down -v`, `prune`, `--remove-orphans` ou exclusão de buckets para concluir um deploy. O InfluxDB do professor ainda depende de credenciais reais somente leitura.
