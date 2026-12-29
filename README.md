# Colab CLI（自定义 OAuth 客户端版）

在终端里开启和使用 Google Colab 服务器：创建 CPU、GPU 或 TPU 运行时，运行本地代码，传输文件，用完关闭。

本项目修改自 Google 的 [google-colab-cli](https://github.com/googlecolab/google-colab-cli)（基于 v0.8.1 之后的 `8ba63ff`），**不是 Google 官方版本**。

## 与官方版的区别

- **使用你自己的 OAuth 客户端登录**。官方版内置 Google Cloud SDK 的公共客户端，本项目已将其移除；没有配置客户端时会直接报错，不会回退。
- **只使用身份信息和 Colab 权限**。不再申请 `cloud-platform` 和 `drive.file`，令牌带有其他权限时会拒绝使用。
- **登录回调改为 `http://localhost`**，支持直接粘贴整个回调网址。
- **只有这一种登录方式**。已移除 `--auth` 选项和 ADC 登录，也不会使用其他客户端签发的旧登录。
- **登录信息存为文件**，不再依赖系统钥匙串，没有桌面的服务器也能用。
- **更新检查指向本仓库**，不再提示官方版本。
- **日志大小有上限**：`~/.config/colab-cli/colab.log` 每个文件最多约 2 MB，保留 3 个。

## 安装

需要 Python 3.12 或更高版本，支持 Linux 和 macOS。请从源码安装：

```bash
git clone https://github.com/zhojielun/google-colab-cli.git
cd google-colab-cli
pip install .
```

> [!WARNING]
> `pip install google-colab-cli` 安装的是**官方版**，会覆盖本项目。

### 更新

```bash
colab update            # 检查本仓库是否有新提交
colab update --install  # 安装新版本
```

程序每天最多自动检查一次，需要本机装有 `git`。不想要自动检查，可以把 `~/.config/colab-cli/settings.json` 中的 `enable_update_check` 改为 `false`。

## 使用自己创建的 OAuth 客户端

本项目没有内置客户端，第一次使用前需要自己创建一个。只需做一次。

### 1. 在 Google Cloud 创建客户端

1. 打开 [Google Cloud Console](https://console.cloud.google.com/)，新建或选择一个项目。
2. 进入 **Google Auth Platform**（旧版叫“OAuth 同意屏幕”），填写应用名称和联系邮箱，并选择用户类型：
   - **Internal**：项目属于 Workspace 组织时推荐，只有组织内的账号能登录。
   - **External**：个人账号使用，需要把自己的邮箱加为测试用户。
3. 进入 **Clients（客户端）**，新建客户端，应用类型选 **Desktop app（桌面应用）**。不要选 Web 类型，否则登录时会报 `redirect_uri_mismatch`。
4. 创建后立即下载 JSON 文件。

文件内容大致如下：

```json
{
  "installed": {
    "client_id": "你的客户端ID.apps.googleusercontent.com",
    "client_secret": "你的客户端密钥",
    "auth_uri": "https://accounts.google.com/o/oauth2/auth",
    "token_uri": "https://oauth2.googleapis.com/token",
    "redirect_uris": ["http://localhost"]
  }
}
```

> [!CAUTION]
> `client_secret` 不要提交到 Git，也不要发给别人。

### 2. 让 Colab CLI 使用它

**推荐：放到默认位置**，以后不用加任何参数。

```bash
mv ~/Downloads/client_secret_*.json ~/.colab-cli-oauth-config.json
chmod 600 ~/.colab-cli-oauth-config.json
```

**或者放在别处**，每次用 `-c` 指定。`-c` 要写在命令前面，并优先于默认位置：

```bash
colab -c /路径/client.json sessions
```

### 3. 登录

```bash
colab sessions
```

1. 在浏览器中打开终端显示的链接，登录并同意授权。
2. 浏览器会跳转到 `http://localhost/...` 并显示无法访问，**这是正常的**。
3. 复制地址栏里的整个网址，粘贴回终端。

登录信息保存在 `~/.config/colab-cli/token.json`，之后不用每次登录。

> [!CAUTION]
> 这个文件是明文，只有你的系统账号能读，但拿到它的人可以使用你的 Colab。不要分享、上传或同步到网盘；怀疑泄露时，请在 [Google 账号的第三方应用页面](https://myaccount.google.com/connections)撤销授权。

### 4. 确认用的是自己的客户端

```bash
colab whoami
```

`Audience` 一行应该是你自己的客户端 ID。

### 5. 限制客户端权限（可选，需要 Workspace 管理员）

在 Workspace 管理控制台进入 **安全 → 访问权限和数据控件 → API 控件 → 管理应用访问权限**，用客户端 ID 添加应用，访问权限选“特定 Google 数据”，只允许：

```text
openid
https://www.googleapis.com/auth/userinfo.email
https://www.googleapis.com/auth/userinfo.profile
https://www.googleapis.com/auth/colaboratory
```

在 Google Cloud 的 Data access 页面填写权限只是声明，不能代替这项设置。

### 6. 避免定期重新登录（可选，需要 Workspace 管理员）

Workspace 的 Google Cloud 会话时长策略也适用于 Colab 权限，到期后会要求重新登录。要豁免本客户端，需要同时做两件事：

1. 在“管理应用访问权限”中，把客户端设为 **受信任（Trusted）**。
2. 在“Google Cloud 会话控制”中，勾选 **豁免受信任的应用（Exempt Trusted apps）**。

> [!WARNING]
> 这与第 5 步只能二选一：受信任的客户端可以申请任何权限，后台不再拦截。选择豁免时，建议把用户类型设为 Internal，关闭 Google Cloud 项目中用不到的 API，并在授权页上拒绝 Colab 以外的权限。

### 更换客户端或密钥

- **换成另一个客户端**：替换 JSON 文件即可，下次运行会自动要求重新登录。
- **只更换了 `client_secret`**：更新 JSON 文件后，运行 `colab logout`，再运行 `colab sessions` 重新登录。

## 快速开始

```bash
colab new                                      # 开一台 CPU 服务器
echo 'print("Hello from Colab!")' | colab exec # 运行代码
colab stop                                     # 用完关闭
```

只有一台服务器时可以省略 `-s 名称`。用完请及时关闭，否则会继续消耗计算单元。

只想跑一个脚本时，用 `colab run`，它会自动开服务器、运行脚本并关闭：

```bash
colab run --gpu T4 --timeout 0 train.py
```

完整的训练流程：

```bash
colab new -s trainer --gpu A100
colab install -s trainer torch transformers
colab exec -s trainer -f train.py --timeout 0
colab download -s trainer checkpoints/model.bin ./model.bin
colab stop -s trainer
```

## 命令一览

运行 `colab <命令> --help` 查看全部选项。

| 命令 | 作用 |
| --- | --- |
| `colab new [-s 名称] [--gpu 型号] [--tpu 型号] [--high-mem]` | 开启服务器 |
| `colab sessions` | 列出正在运行的服务器 |
| `colab status [-s 名称]` | 查看硬件和状态 |
| `colab stop [-s 名称]` | 关闭服务器 |
| `colab restart-kernel [-s 名称]` | 重启内核，清空变量 |
| `colab url [-s 名称] [--open]` | 获取或打开浏览器链接 |
| `colab run [--gpu 型号] [--keep] [--timeout 秒] 脚本 [参数...]` | 在新服务器上运行脚本，结束后自动关闭 |
| `colab exec [-s 名称] [-f 文件] [--timeout 秒]` | 运行标准输入、`.py` 或 `.ipynb` 中的代码 |
| `colab repl [-s 名称]` | 交互式 Python |
| `colab ssh [-s 名称] [-- 命令]` | 打开终端，或运行一条命令（需要本机有 `ssh` 和密钥） |
| `colab ls` / `upload` / `download` / `rm` / `edit` | 管理服务器上的文件 |
| `colab install [-s 名称] 包名...` | 安装 Python 包，也可用 `-r` 指定依赖文件 |
| `colab log [-s 名称] [-o 文件]` | 查看或导出运行记录 |
| `colab usage` | 查看计算单元余额 |
| `colab logout` | 清除本机登录 |
| `colab update [--install]` | 检查或安装本仓库的新版本 |
| `colab auth` | 在服务器内登录 GCP，与本工具的登录无关 |
| `colab drivemount` | 挂载 Google 云端硬盘 |

可选 GPU：`T4`、`L4`、`G4`、`H100`、`A100`；可选 TPU：`v5e1`、`v6e1`。能否使用取决于账号权限和 Colab 的实时供应。

全局选项要写在命令前面，例如 `colab --config 文件 sessions`：

| 选项 | 作用 |
| --- | --- |
| `-c, --client-oauth-config 路径` | OAuth 客户端 JSON，默认 `~/.colab-cli-oauth-config.json` |
| `--config 路径` | 会话状态文件，默认 `~/.config/colab-cli/sessions.json` |
| `--logtostderr` | 在终端显示调试日志 |

## 计算单元消耗

Google 没有公布各型号的费率，而且会调整，下表仅供参考。实际费率以 `colab usage` 显示的 `Usage rate` 为准。

**实测数据**（2026 年 12 月，由 `colab usage` 所用的接口返回）：

| 配置 | 开启参数 | 每小时消耗 | 100 单元约可用 |
| --- | --- | ---: | ---: |
| CPU | 无 | 0.08 | 1250 小时 |
| CPU 大内存 | `--high-mem` | 0.26 | 385 小时 |
| T4 | `--gpu T4` | 1.32 | 76 小时 |
| T4 大内存 | `--gpu T4 --high-mem` | 2.17 | 46 小时 |
| L4 | `--gpu L4` | 2.73 | 37 小时 |
| A100 大内存 | `--gpu A100 --high-mem` | 13.10 | 7.6 小时 |

**未实测，来自网上的用户报告**：

| 配置 | 开启参数 | 每小时消耗 | 数据时间 |
| --- | --- | ---: | --- |
| A100 | `--gpu A100` | 约 7 | 2026 年 11 月前后 |
| G4 | `--gpu G4` | 约 12.35 | 2026 年 12 月 |
| H100 | `--gpu H100` | 约 18.05 | 2026 年 7 月 |
| TPU v5e-1 | `--tpu v5e1` | 约 2.92 | 2026 年 7 月 |
| TPU v6e-1 | `--tpu v6e1` | 约 4.08 | 2026 年 7 月 |

- 有用户报告多种 GPU 的费率从 2026 年 10 月底起上涨，所以 7 月的数据很可能偏低。来源：[Colab Compute Units](https://fastero.com/blog/colab-compute-units)、[colabtools#6194](https://github.com/googlecolab/colabtools/issues/6194)。
- 只有 CPU、T4 和 A100 可以选大内存。L4、G4、H100 和 TPU 只有一种规格，加 `--high-mem` 不起作用。
- 从开启到关闭都会计费，空闲时也一样。同时开多台时，费率相加。

## 常见问题

**提示 `OAuth client config not found`**：没有找到客户端 JSON，请按“使用自己创建的 OAuth 客户端”配置。

**经常要求重新登录**：提示 `Your Google Workspace requires signing in again` 时，是 Workspace 的会话时长策略，见上文第 6 步。如果是每 7 天一次，通常是因为同意屏幕为 External 且处于 Testing 状态，可改为 Internal 或正式发布。

**提示 `Refusing to use this sign-in`**：令牌带有本工具不需要的权限。运行 `colab logout`，再运行 `colab sessions` 重新登录。

**申请 GPU 时返回 503**：通常是该型号暂时没有空闲，可以稍后重试、换个时段或改用 T4。

**`exec` 或 `run` 提示超时**：默认 30 秒没有输出就会停止等待。`exec` 超时后，服务器上的代码仍在运行；`run` 超时后会关闭服务器，除非加了 `--keep`。长任务请加 `--timeout 0`，表示不限时。

**提示 `input is not a terminal`**：登录已失效，而当前命令的输入来自管道或 SSH，无法登录。请先在终端运行 `colab sessions` 登录，再重试。

**`drivemount` 的授权页显示其他客户端**：云端硬盘授权由 Colab 自己的客户端完成，并会申请整个云端硬盘的权限，不受本项目的权限设置限制。

## 开发

```bash
uv run pytest tests/
uv run ruff check .
uv run ruff format .
```

设计文档在 [`docs/`](docs/)，开发约定见 [`AGENTS.md`](AGENTS.md)。

## 许可证

本项目沿用 [Apache License 2.0](LICENSE)，原始代码版权归 Google LLC 所有，修改内容见“与官方版的区别”。使用时还需遵守 [Colab 服务条款](https://research.google.com/colaboratory/tos_v6.html)和 [Google 隐私权政策](https://policies.google.com/privacy)。
