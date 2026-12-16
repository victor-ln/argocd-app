# argocd-app

API **FastAPI** de demonstração para o laboratório de **GitOps com ArgoCD**
([`k8s-manifests`](https://github.com/victor-ln/k8s-manifests)). É um CRUD bobo
in-memory cuja função real é **provar o ciclo de CD**: cada release gera uma imagem nova
que reporta a própria versão na rota `/version`.

> A imagem é publicada em **Docker Hub: `vlimanu/argocd-app`**. Os manifestos K8s que o
> ArgoCD observa vivem no repo **`gitops-manifests`** (não aqui) — este repo é só o
> **source** (código + Dockerfile + CI).

## Rotas

| Método | Rota          | O que faz                                            |
| ------ | ------------- | ---------------------------------------------------- |
| GET    | `/version`    | versão do build (vinda da tag via `--build-arg`)     |
| GET    | `/health`     | liveness probe (`{status, version}`)                 |
| GET    | `/items`      | lista os itens                                       |
| POST   | `/items`      | cria um item (`{name, description?}`) → 201          |
| GET    | `/items/{id}` | busca um item (404 se não existe)                    |
| PUT    | `/items/{id}` | substitui um item (404 se não existe)                |
| DELETE | `/items/{id}` | remove um item → 204 (404 se não existe)             |
| GET    | `/items/{id}/enrich` | completa o item com hostname e versão do podinfo |

O store é em memória — **some no restart do Pod** (proposital; o foco é o pipeline).

## Rodar local

```sh
uv sync --frozen
APP_VERSION=1.2.3 uv run fastapi run app/main.py   # http://localhost:8000
curl localhost:8000/version                          # {"version":"1.2.3"}
```

Sem `APP_VERSION`, a versão cai no `.env` local (`dev`/`1.0.0`). Docs interativas em
`/docs`.

Testes: `uv run pytest`.

## Observabilidade

A API usa o SDK do OpenTelemetry com instrumentação do FastAPI (span `SERVER` por rota) e do
cliente `httpx` (span `CLIENT` por chamada ao podinfo, com `traceparent` propagado). Tudo é
configurado pelas variáveis padrão `OTEL_*`:

| Variável | Efeito |
| -------- | ------ |
| `OTEL_EXPORTER_OTLP_ENDPOINT` | liga a exportação OTLP de traces e métricas; sem ela, nada é exportado e a API sobe normal |
| `OTEL_EXPORTER_OTLP_PROTOCOL` | só `http/protobuf` (porta 4318); outro valor faz a API falhar na subida |
| `OTEL_SERVICE_NAME` | `service.name` dos traces e métricas (`service.version` vem de `APP_VERSION`) |
| `OTEL_TRACES_EXPORTER` / `OTEL_METRICS_EXPORTER` | `otlp`, `console` ou `none`; sobrepõem a escolha pelo endpoint |
| `OTEL_TRACES_SAMPLER` | amostragem; o padrão do SDK é `parentbased_always_on` |

O log sai em JSON no stdout, um objeto por linha, inclusive o access log do uvicorn depois do
startup. Dentro de uma requisição, a linha leva `trace_id` e `span_id` do span corrente, que o
coletor usa para ligar o log ao trace.

### Rota `GET /items/{id}/enrich` e o podinfo

`PODINFO_URL` aponta para o podinfo. Sem ela, a rota devolve o item com `podinfo: null` e não
chama ninguém. Com ela, a rota consulta `/` do podinfo e aceita dois parâmetros para provocar
falha de propósito, antes da consulta:

- `upstream_status=<200-599>` chama `/status/<code>` no podinfo; 4xx e 5xx viram `502` aqui,
  com os spans `CLIENT` e `SERVER` em erro;
- `upstream_delay_seconds=<1-10>` chama `/delay/<s>`, e a resposta atrasa esse tempo.

Podinfo inacessível dá `502`; sem resposta em 15 s, `504`.

### Flag de cardinalidade

`HIGH_CARDINALITY=true` (desligada por padrão) põe o caminho bruto em dois lugares que viram
rótulo de métrica: no atributo `url.path` do contador `app.item.requests` (exportado por OTLP)
e no nome do span `SERVER` (`GET /items/42` em vez de `GET /items/{item_id}`), que o Tempo
transforma em `span_name` nas span metrics. Serve para demonstrar explosão de cardinalidade;
com a flag desligada, o contador só tem `http.request.method` e `http.route`.

### Ver local, com o exportador de console

```sh
OTEL_SERVICE_NAME=argo-app OTEL_TRACES_EXPORTER=console OTEL_METRICS_EXPORTER=none \
  uv run fastapi run app/main.py
curl -X POST localhost:8000/items -H 'Content-Type: application/json' -d '{"name":"demo"}'
curl localhost:8000/items/1/enrich
```

O `trace_id` da linha de log da requisição é o mesmo do span impresso no console (em lote, a cada 5 s, e ao encerrar o processo).

## Build da imagem

```sh
docker build -t argocd-app --build-arg APP_VERSION=1.2.3 .
docker run -p 8000:8000 argocd-app
curl localhost:8000/version                          # {"version":"1.2.3"}
```

### Como a versão flui

`--build-arg APP_VERSION` → `ARG`/`ENV APP_VERSION` (Dockerfile) → `pydantic-settings`
(`app/config/settings.py`, campo `app_version`) → rota `/version`. Variável de ambiente
**sobrepõe** o `.env`, e o `.env` **não** entra na imagem (está no `.dockerignore`) — então
a versão da imagem vem 100% do build-arg (default `dev` se omitido).

## Pipeline de release & CD

Um workflow só, `.github/workflows/release.yml`, chama os templates reutilizáveis de
`victor-ln/ci-templates`. Os jobs se ligam por `needs`:

1. **push na `main`** — `release` roda o semantic-release com o `GITHUB_TOKEN` e cria a tag
   `vX.Y.Z` e o GitHub Release. Se houve versão nova, `build-image` publica
   `vlimanu/argocd-app:X.Y.Z` (com `--build-arg VERSION=X.Y.Z`) e `deploy-dev` abre o PR de bump
   de `projects/poc/argo-app/overlays/dev` para `X.Y.Z`. Sem versão nova, nada é buildado.
2. **promoção para prod (manual)** — *Actions → Release → Run workflow* com `version: X.Y.Z` e
   `environment: prod`: `promote` confere que a imagem `X.Y.Z` existe e re-tageia o mesmo digest
   como `latest` (sem rebuild); `deploy-prod` abre o PR de bump de
   `projects/poc/argo-app/overlays/prod`.
3. **re-apontar o dev (manual)** — o mesmo disparo com `environment: dev` só abre o PR de bump do
   overlay de dev para a tag informada (ex.: voltar o dev para uma versão anterior).

Como build e bump são jobs do mesmo run, nada depende de a tag disparar outro workflow — por
isso o `GITHUB_TOKEN` basta para o release e não há token pessoal no fluxo. O PR de bump é
commitado e aberto pelo GitHub App `victor-ln-lab-ci` (autor `victor-ln-lab-ci[bot]`, commit
"Verified"), aprovado pelo guarda do `gitops-manifests` com o app `victor-ln-lab-approver` e
mesclado por auto-merge.

O CI nunca usa kubeconfig. Ele publica imagem e altera o repo `gitops-manifests`; o
ArgoCD, rodando no cluster `poc-prod`, reconcilia tanto `poc-prod` quanto `poc-dev`.

### Bump por tipo de commit (convencional)

| Tipo                                                | Release  |
| --------------------------------------------------- | -------- |
| `feat:`                                             | minor    |
| `fix:` / `perf:`                                    | patch    |
| `feat!:` / `BREAKING CHANGE:`                       | major    |
| `refactor:` `chore:` `docs:` `test:` `ci:` `build:` | nenhum   |

### Secrets/vars necessários (no GitHub deste repo)

- **Secrets:** `REGISTRY_USER` (= `vlimanu`), `REGISTRY_PASSWORD` (access token do Docker
  Hub) e `CI_BOT_PRIVATE_KEY` (chave privada do GitHub App `victor-ln-lab-ci`).
- **Variables:** `CI_BOT_APP_ID` (ID do app `victor-ln-lab-ci`), `GITOPS_MANIFEST_REPO`
  (`victor-ln/gitops-manifests`), `GITOPS_MANIFEST_BRANCH` (`main`) e `GITOPS_BUMP_ENABLED`
  (`true` liga os jobs de bump).

O passo a passo completo do GitOps (instalar ArgoCD, Connect Repo, criar Applications,
rollback) está em
[`k8s-manifests/docs/gitops-argocd.md`](https://github.com/victor-ln/k8s-manifests/blob/main/docs/gitops-argocd.md).
