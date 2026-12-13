# fei-ai-hub 组织级 GitHub Actions

本仓库提供组织统一的 CI/CD 可复用 workflow 和 starter workflow 模板。

## GHCR 镜像发布

可复用 workflow：

```text
fei-ai-hub/.github/.github/workflows/ghcr-publish.yml@main
```

它负责：

- 使用 `GITHUB_TOKEN` 登录 GHCR，不使用个人 PAT
- 构建 `linux/amd64` + `linux/arm64` 多架构镜像
- 默认分支推送发布 `main` tag
- `v*` tag 发布同名 tag，并更新 `latest`
- 构建参数 `VERSION` 默认为 tag 名或 `main`
- 推送后校验 package 可见性，不符合预期时让 workflow 失败

### 新项目接入

在项目仓库的 `.github/workflows/` 中新增发布 job：

```yaml
name: ci

on:
  push:

permissions:
  contents: read

jobs:
  test:
    runs-on: ubuntu-latest
    steps:
      - uses: actions/checkout@v7.0.1
      - run: echo "replace with real tests"

  publish:
    needs: test
    if: >-
      github.event_name == 'push' && (
        github.ref == format('refs/heads/{0}', github.event.repository.default_branch) ||
        startsWith(github.ref, 'refs/tags/v')
      )
    permissions:
      contents: read
      packages: write
    uses: fei-ai-hub/.github/.github/workflows/ghcr-publish.yml@main
    with:
      image_name: ${{ github.event.repository.name }}
      visibility: public
```

也可以直接在 GitHub 的 **Actions → New workflow** 中选择组织模板：

```text
Publish container image to GHCR
```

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
- 本 workflow 只构建和发布镜像；测试、漏洞扫描等前置 job 由项目自己的 CI 负责，并通过 `needs` 控制发布顺序。
- 生产部署只允许拉取固定 `v*` tag，不要使用 `main` 或 `latest`。

## 目录

```text
.github/workflows/ghcr-publish.yml       # 可复用 workflow
workflow-templates/ghcr-publish.yml      # 组织 starter workflow
workflow-templates/ghcr-publish.properties.json
```
