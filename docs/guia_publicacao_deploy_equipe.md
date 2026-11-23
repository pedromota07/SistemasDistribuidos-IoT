# Publicação do código e atualização do anfitrião da equipe

Este guia separa **entrega de código via GitHub** de **implantação de serviços e dados**. A mudança no GitHub não altera automaticamente o banco PostgreSQL, os buckets, as credenciais, os volumes ou os containers em execução.

## 1. Versão de código entregue

Branch para revisão: `feat/fotografias-protegidas-ocr-v3`.

Mudanças incluídas na branch: separação dos modos de OCR (`-ocr-det` e `-ocr-sempre`), reconciliação opt-in, migração aditiva `006_referencias_versionadas_fotografias.sql`, código para ler o `VersionId` original e ferramentas de manutenção para um bucket SeaweedFS protegido com Object Lock.

Esses arquivos **não significam que a implantação está pronta no computador do anfitrião**. Leia `docs/relatorio_fase1c_fotografias_protegidas.md` e o relatório de pré-implantação antes de planejar a troca.

## 2. Como o colaborador recebe somente o código

No computador do colaborador, **com o working tree limpo**, executar na pasta do repositório:

```powershell
git fetch origin
git switch --track origin/feat/fotografias-protegidas-ocr-v3
git log -1 --oneline
```

Se a branch já existir localmente, usar `git switch feat/fotografias-protegidas-ocr-v3` e `git pull --ff-only`. Não executar `git reset --hard` para forçar a atualização de um diretório com trabalho local.

Caso a branch seja incorporada à `main` após revisão, basta `git switch main` e `git pull --ff-only`. Até lá, `git pull` na `main` **não recebe** essas mudanças.

## 3. O que git pull NÃO faz

- Não substitui as imagens Docker em execução nem recria os contêineres.
- Não executa a migração SQL 006 e não altera dados de usuários ou fotografias.
- Não cria o novo bucket protegido nem sua política e retenção.
- Não transporta `.env`, `.secrets`, volumes do PostgreSQL/SeaweedFS ou as fotografias.
- Não autoriza a migração de fotografias históricas e não transforma dados do anfitrião em cópias do ambiente local.
- Não disponibiliza o InfluxDB do professor.

## 4. Antes de implantar no anfitrião

1. Identificar o computador e o projeto Compose com dados reais; conferir volumes, redes e versões de imagem.
2. Verificar usuários, fotografias, tarefas, resultados, buckets e bytes por SHA-256 em modo somente leitura.
3. Dimensionar a capacidade, incluindo slots do SeaweedFS, versões e retenção. Não repetir o valor de laboratório automaticamente.
4. Fazer backup consistente conjunto de PostgreSQL e SeaweedFS, com segredos/configurações em destino seguro, e **testar restauração isolada**.
5. Congelar as imagens de retorno e ensaiar rollback antes de criar reservas protegidas.
6. Aprovar a janela de manutenção, o nome do bucket, o período de retenção, permissões S3 e os ajustes do Compose.
7. Apenas após aprovação: configurar credenciais e bucket, aplicar a migração 006, reconstruir/recriar somente serviços necessários e validar login, upload de uma foto de teste, VersionId, download, SHA-256 e YOLO/OCR.
8. Preservar `RECONCILIAR_TAREFAS_ANALISE=0` enquanto não for autorizado o reprocessamento geral.

**Atenção:** após o primeiro upload protegido, não realizar rollback para uma API que ignore `VersionId`. A aplicação antiga pode devolver a versão mais recente incorreta.

## 5. MinIO e câmera legada

A retirada do MinIO é uma mudança **separada**: o `camera-producer` ainda usa o bucket `fotos` no MinIO e publica a referência via MQTT. Não remova os serviços ou volumes enquanto não houver substituto integrado ao SeaweedFS, teste da publicação MQTT e inventário dos arquivos antigos. A futura mudança de código também exigirá ajuste do runtime de cada anfitrião.

## 6. Segurança

Não versionar `.env`, `.secrets`, chaves de JWT, tokens de acesso, dumps do PostgreSQL, fotografias privadas nem artefatos em `.local`. Não executar `docker compose down -v`, `docker volume prune` ou exclusão de buckets como parte de uma atualização de código.
