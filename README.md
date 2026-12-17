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

## 目录

```text
.github/workflows/ghcr-publish.yml       # 可复用 workflow（仅构建/发布镜像）
workflow-templates/ghcr-publish.yml      # 组织 starter workflow（tag 驱动发布骨架，需按项目定制）
workflow-templates/ghcr-publish.properties.json
```
