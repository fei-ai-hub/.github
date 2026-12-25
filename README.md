# fei-ai-hub 组织级 GitHub Actions

本仓库提供组织统一的 GitHub Actions 可复用 workflow、starter workflow 模板和发布接入说明。组织级发布与部署规约见 [`fei-ai-hub/ai-develop`](https://github.com/fei-ai-hub/ai-develop)：

- [版本发布规约](https://github.com/fei-ai-hub/ai-develop/blob/main/docs/release-conventions.md)
- [Docker 部署规范](https://github.com/fei-ai-hub/ai-develop/blob/main/docs/deployment-conventions.md)
- [项目新建约定](https://github.com/fei-ai-hub/ai-develop/blob/main/docs/project-conventions.md)

## GHCR 镜像发布 reusable workflow

```text
fei-ai-hub/.github/.github/workflows/ghcr-publish.yml@main
```

它只负责镜像发布阶段：

- 使用 `GITHUB_TOKEN` 登录 GHCR，不使用个人 PAT
- 构建 `linux/amd64` + `linux/arm64` 多架构镜像
- 按调用方 `github.ref` 生成镜像 tag：默认分支（仅项目显式启用时）发布 `main` tag；tag ref 发布同名 `vX.Y.Z` tag 并更新 `latest`
- 构建参数 `VERSION` 默认为 tag 名（tag ref）或 `main`
- 推送后校验 package 可见性，不符合预期时让 workflow 失败

> **重要：该 reusable workflow 不校验 tag 是否规范、版本号是否一致、默认分支 CI 是否通过，也不会创建 GitHub Release。** 调用方必须先完成 tag 驱动的发布门禁：
>
> 1. 版本号提交已推送到默认分支，并包含所有版本声明变更；
> 2. 该提交默认分支 CI（测试、E2E、浏览器/UI E2E 等必需 job）全部通过；
> 3. 在该提交上创建并推送 annotated tag `vX.Y.Z`（不得使用轻量 tag）；
> 4. 发布 workflow 校验：tag 在远端存在且为稳定版 annotated tag、目标提交属于默认分支、仓库版本声明与 tag 一致、该提交默认分支 CI push 运行已完成且必需 job 全部成功（未完成时只允许有界等待，失败/超时停止）；
> 5. 校验通过后幂等确保非 draft、非 prerelease 的 GitHub Release 存在，并以 **tag ref** 调用本 reusable workflow。
>
> 仅校验 tag 存在不足以发布。tag 由维护者在收到明确发布指令后创建；不得由普通 push/PR 自动打 tag 或自动发布。发布校验失败时不得创建 Release 或发布镜像；修复/重跑 CI 后可对同一 tag 使用 `workflow_dispatch --ref vX.Y.Z` 重跑发布 workflow。

### 新项目接入（tag 驱动发布）

项目需要提供自己的 tag 驱动 `release` workflow，基本结构：

```text
verify   # 校验 annotated tag、默认分支提交、版本声明、默认分支 CI 必需 job
  ↓
release  # 幂等确保非 draft、非 prerelease GitHub Release 存在（Release notes 按模板）
  ↓
publish  # uses: fei-ai-hub/.github/.github/workflows/ghcr-publish.yml@main
```

推荐触发：

```yaml
on:
  push:
    tags: ["v*"]
  workflow_dispatch:
```

- 新项目必须在 `verify` job 中接入项目版本一致性校验和 CI 门禁；不要直接让 `publish` job 仅依赖普通 `push` 或裸 `v*` tag。
- 发布 job 必须 `needs` 校验/Release job，并确保运行在 tag ref 上（tag push 天然满足；`workflow_dispatch` 必须指定 `--ref vX.Y.Z`，否则 reusable workflow 会按分支生成 `main` tag）。
- 可参考组织内完整实现：[`notify-hub/.github/workflows/release.yml`](https://github.com/fei-ai-hub/notify-hub/blob/main/.github/workflows/release.yml)。
- 可直接在 GitHub 的 **Actions → New workflow** 中选择组织 starter workflow `Publish container image to GHCR`。该模板提供 tag 驱动骨架（tag 结构校验、项目脚本占位、Release 幂等创建与 reusable publish 调用）；使用前必须按项目实际版本文件、CI job 名与 notes 生成脚本完成定制，否则 `verify` 会失败并阻止发布，这是有意的安全默认值。

### 输入

| 输入 | 默认值 | 说明 |
| --- | --- | --- |
| `image_name` | 仓库名 | GHCR 镜像名，会转成小写；最终镜像为 `ghcr.io/<org>/<image_name>` |
| `context` | `.` | Docker build context |
| `dockerfile` | `Dockerfile` | Dockerfile 路径 |
| `platforms` | `linux/amd64,linux/arm64` | 目标平台 |
| `visibility` | `public` | 期望的 package 可见性：`public`、`private`、`any` |
| `version_build_arg` | `VERSION` | 版本构建参数名；设为空字符串则不传 |
| `extra_build_args` | 空 | 额外构建参数，每行一个 `KEY=VALUE` |

### 可见性规则

- 使用 `GITHUB_TOKEN` 推送、仓库为 public、组织允许 Public Package 创建时，新 package 首次发布应继承为 public。
- 如果 package 仍是 private，workflow 会在 `Verify package visibility` 步骤直接失败，并提示检查组织 Package Creation 策略和镜像发布方式。
- 已有 private package 不会因为仓库或组织设置变化自动变 public，需要一次性手动修改。
- `visibility: any` 会跳过校验，仅用于明确要发布 private package 的项目。

### 注意

- 不要用个人 PAT 登录 GHCR 发布镜像；这会破坏 package 与仓库的继承关系。
- `public` 不可逆：package 一旦公开，不能改回 private。
- 本 reusable workflow 只构建和发布镜像；测试、漏洞扫描、tag/版本/CI 门禁和 GitHub Release 创建由项目的 tag 驱动 release workflow 负责，并通过 `needs` 控制发布顺序。
- 默认分支 push 只运行 CI 测试；`:main` 开发镜像仅在项目显式启用时发布，不部署生产。
- 生产部署只允许拉取固定 `v*` tag，不要使用 `main` 或 `latest`。
- 修改本仓库的 reusable workflow、starter template 或组织发布/部署规约时，同步更新 [`fei-ai-hub/ai-develop`](https://github.com/fei-ai-hub/ai-develop) 中对应文档与链接，保持规约和工作流一致。

## Bot 自动合并 reusable workflow

```text
fei-ai-hub/.github/.github/workflows/bot-automerge.yml@main
```

用于受控的 Bot PR 自动合并。PR 作者由 `allowed_pr_authors` 白名单控制：未配置时默认只允许当前 merge bot 自己创建的 PR；配置后允许指定 Bot（如 `fei-ai-hub-coding-bot[bot]`）作为 PR 作者，并由 merge bot（当前为 `fei-ai-hub-review-bot`）执行合并。`allowed_release_pr_authors` 可额外允许指定发布 Bot（如 `fei-ai-hub-release-bot[bot]`）对格式完整的发布 PR 自动合并；未配置时发布 PR 保持排除。不自动 Approve，不绕过必需 CI、线性历史、force push/删除限制。

### 调用方式

各启用试点的仓库保留一个薄触发入口（`workflow_run` 触发器不能定义在 reusable workflow 中）：

```yaml
name: bot-automerge

on:
  workflow_run:
    workflows: ["ci"]
    types: [completed]
  workflow_dispatch:

permissions:
  contents: read
  issues: write
  pull-requests: write

jobs:
  automerge:
    uses: fei-ai-hub/.github/.github/workflows/bot-automerge.yml@main
    with:
      review_bot_app_id: ${{ vars.REVIEW_BOT_APP_ID }}
      required_jobs: test,ui-e2e
      allowed_pr_authors: fei-ai-hub-coding-bot[bot]
      allowed_release_pr_authors: fei-ai-hub-release-bot[bot]
    secrets:
      REVIEW_BOT_PRIVATE_KEY: ${{ secrets.REVIEW_BOT_PRIVATE_KEY }}
```

仓库需完成：

- 在仓库 Actions 中可访问组织 Variable `REVIEW_BOT_APP_ID` 与组织 Secret `REVIEW_BOT_PRIVATE_KEY`，或传入同等仓库级凭据
- `fei-ai-hub-review-bot` 已安装到该仓库
- Ruleset 的审批豁免仅允许 `fei-ai-hub-review-bot`（pull_request 模式），基础硬门禁不添加 bypass
- CI 工作流路径为 `.github/workflows/ci.yml`，或通过 `workflow_path` 指定
- `required_jobs` 必须与 Ruleset 必需检查和 `ci.yml` 中的聚合/必需 job 一致
- 需要允许 coding-bot 等 Bot 提交的 PR 自动合并时，显式配置 `allowed_pr_authors`；需要允许 release-bot 创建的合法发布 PR 自动合并时，显式配置 `allowed_release_pr_authors`；merge bot 的 App 与 Secret 仍用于执行合并

### 输入

| 输入 | 默认值 | 说明 |
| --- | --- | --- |
| `review_bot_app_id` | 必填 | 执行合并的 Bot（Review/合并 Bot）的 GitHub App ID（推荐读组织 Variable `REVIEW_BOT_APP_ID`） |
| `required_jobs` | 必填 | 逗号分隔的必需 CI job 名，例如 `test,ui-e2e` 或 `test,e2e,browser-e2e` |
| `allowed_pr_authors` | 空 | 逗号分隔的允许 PR 作者登录名；为空时默认仅允许当前 merge bot 自身，例如配置 `fei-ai-hub-coding-bot[bot]` 允许 coding-bot PR |
| `allowed_release_pr_authors` | 空 | 逗号分隔的允许自动合并发布 PR 的 release bot 登录名；为空时排除所有发布 PR；例如配置 `fei-ai-hub-release-bot[bot]` |
| `workflow_path` | `.github/workflows/ci.yml` | 匹配 PR/main CI 运行使用的 workflow 路径 |
| `extra_sensitive_paths` | 空 | 额外逗号分隔的敏感路径；这些路径的 PR 转人工审批 |

内置敏感路径规则：`.github/workflows/**`、`.github/actions/**` 以及发布/自动合并相关脚本（`scripts/bot_automerge.py`、`scripts/check_release_pr.py`、`scripts/check_release_version.py`、`scripts/generate_release_notes.py`、`scripts/verify_release_ci.py`、`scripts/bump_version.py`）。

### 自动合并资格

- PR 作者必须在 `allowed_pr_authors` 白名单中（或对于发布 PR，在 `allowed_release_pr_authors` 白名单中）；未配置时仅允许当前 merge bot 自身；人类 PR 和未列入白名单的 Bot PR 不满足条件
- PR 内所有 commit 的 `author.login` 与 `committer.login` 必须与 PR 作者一致；缺失、无法识别或不一致时转人工（`needs-human-approval`），rebase 更新后与合并前再次校验
- 合法发布 PR 的额外条件：带 `release` 标签、分支为 `release/vX.Y.Z`、标题为 `chore(release): vX.Y.Z` 且两者版本一致；作者必须在 `allowed_release_pr_authors` 白名单中；其他发布 PR 或格式不完整/版本不一致的发布 PR 不自动合并
- 同仓库、非 draft、目标默认分支，排除 `needs-human-approval` 标签 PR
- 敏感路径（`.github/workflows/**`、`.github/actions/**`、发布/自动合并脚本等）对所有作者和发布 PR 始终要求人工审批，不执行 commit 身份自动合并校验；workflow 类 PR 按组织规约由有 `Workflows` 权限的维护者提交/推送、coding-bot 创建 PR 后强制人工 Approve
- PR 自身 CI 与默认分支最新提交 CI 均完成且必需 job 成功；否则等待或转人工
- PR 分支落后时尝试 `gh pr update-branch --rebase`，失败转人工
- 全部门禁通过并复核 base/head SHA 后，使用 `GITHUB_TOKEN` 添加 `automerge` 审计标签并调用 merge bot token 以 Rebase and merge 合并
- 合并前不执行 PR 代码；脚本从受信任的组织 `.github` 仓库 checkout

### 注意

- Reusable workflow 无法声明 `workflow_run` 触发器，各仓库仍需薄调用入口
- 本仓库 `.github` 的 workflow 变更会影响所有试点仓库，应配置保护规则并要求人工审查
- `@main` 便于统一升级；如需更严格供应链控制，可把调用 ref 固定到经审查的 commit SHA，升级时单独更新调用方

## 目录

```text
.github/workflows/bot-automerge.yml     # 受控 Bot 自动合并 reusable workflow
.github/workflows/ghcr-publish.yml       # 可复用 workflow（仅构建/发布镜像）
scripts/bot_automerge.py                 # Bot 自动合并判定与执行脚本
scripts/test_bot_automerge.py            # 自动合并脚本单元测试
workflow-templates/ghcr-publish.yml      # 组织 starter workflow（tag 驱动发布骨架，需按项目定制）
workflow-templates/ghcr-publish.properties.json
```
