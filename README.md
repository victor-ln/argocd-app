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

O store é em memória — **some no restart do Pod** (proposital; o foco é o pipeline).

## Rodar local

```sh
uv sync --frozen
APP_VERSION=1.2.3 uv run fastapi run app/main.py   # http://localhost:8000
curl localhost:8000/version                          # {"version":"1.2.3"}
```

Sem `APP_VERSION`, a versão cai no `.env` local (`dev`/`1.0.0`). Docs interativas em
`/docs`.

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

Um workflow só, `.github/workflows/release.yml`, chama os templates de
`victor-ln/ci-templates` fixados pelo SHA de um commit. Os jobs se ligam por `needs`:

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
