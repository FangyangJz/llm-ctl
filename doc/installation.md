# 安装与维护

[返回首页](../README.md) · [配置服务](configuration.md) · [故障排查](operations.md#故障排查)

## 选择入口

| 运行方式 | 需要准备 | 如何打开 |
| --- | --- | --- |
| Studio 桌面版 | Linux x86_64、GTK 3、WebKitGTK 4.1、curl、setsid 和兼容的 glibc | 应用菜单中的「LLM 服务控制台」 |
| Web 源码版 | Python 3.10+、venv、Tkinter、Node.js 22.12+、npm | `./web/start.sh` |
| 经典 Tkinter 版 | Python 3、Tkinter、图形桌面 | `python3 llm_ctl.py` |

运行 GPU 推理另需 Docker、NVIDIA 驱动和 NVIDIA Container Toolkit。在启动服务前执行 `docker ps`、`nvidia-smi`，确认当前用户可以访问 Docker 且能看到目标显卡。仅打开控制台不会下载模型权重。

## 桌面版

从源码构建时，在 Web 依赖之外还需 C 编译器、pkg-config、GTK 3 和 WebKitGTK 4.1 开发文件。构建脚本在缺少 WebKitGTK 开发包时会尝试用 apt 下载头文件到 `build/gtk-dev`。

```bash
./build.sh
./desktop/install.sh
```

构建输出为 `dist/llm-ctl-x86_64.AppImage`。安装脚本将其复制到 `~/Applications/`，写入图标和桌面菜单，并把已有安装包和菜单项备份到 `~/Applications/llm-ctl-backups/<时间戳>/`。

只有成品包时，将它放在 `~/Applications/`，无需在目标机器上安装 Python 和 Node.js。遇到 `libfuse.so.2` 缺失时可用解包模式启动。

```bash
chmod +x ~/Applications/llm-ctl-x86_64.AppImage
APPIMAGE_EXTRACT_AND_RUN=1 ~/Applications/llm-ctl-x86_64.AppImage
```

桌面窗口优先复用本机已有的 Studio 服务。若窗口自行启动了后端，关闭窗口时会同时关闭该后端，正在下载的任务下次打开后需手动继续。两种模式都不会随窗口关闭而停止推理容器。

## 后台运行

在支持 systemd 用户服务的机器上，从项目根目录启动。该命令创建临时用户服务，退出终端后仍可运行，不设置开机自启。

```bash
./web/start.sh --background
systemctl --user status llm-ctl-web
journalctl --user -u llm-ctl-web -n 100
```

需要停止时执行 `systemctl --user stop llm-ctl-web`。如果 8765 已被内置后端占用，先关闭当前桌面窗口，启动后台服务后再打开桌面版。

| 环境变量 | 用途 |
| --- | --- |
| `LLM_WEB_PORT` | 控制台端口，默认 8765。桌面入口和客户端也要使用相同端口。 |
| `LLM_WEB_HOME` | 独立的配置、聊天记录和性能数据库目录 |
| `LLM_MODEL_DIR` | 下载中心的专用目录，避免多个 Web 进程共用 |

启动脚本会尝试为已获 Docker 组授权的用户刷新当前进程的组身份。它不会授予新权限，Web 页面也不收集 sudo 密码。

## 配置与迁移

Studio 首次启动时，从经典版复制服务配置和已有的网关 YAML。没有经典配置时使用项目默认值。之后两个版本独立保存配置，但可能操作同名容器。

| 路径 | 内容 |
| --- | --- |
| `~/.config/llm-ctl/storage-root` | 一行绝对路径，指定宿主机存储根目录 |
| `~/.config/llm-ctl/web/config.json` | Studio 服务卡片 |
| `~/.config/llm-ctl/web/litellm_config.yaml` | Studio 网关配置副本 |
| `~/.config/llm-ctl/web/scheduler.json` | 各服务的自动调度规则 |
| `~/.config/llm-ctl/web/chat.db` | 明文聊天记录 |
| `~/.config/llm-ctl/web/requests.sqlite` | 请求指标 |
| `~/.config/llm-ctl/config.json` | 经典版服务卡片 |
| `~/.config/llm-ctl/profiles.json` | 容量规划器的自定义档案 |

迁移前先暂停下载，停止控制台，再按需备份配置。不要直接分享配置目录，其中可能包含环境变量、认证信息和聊天内容。迁移后检查 `cache_dir`、`model_path`、GPU 编号和网关挂载路径。

权重缓存可以单独同步。以下示例假定两台主机都使用默认存储根目录，目标目录已创建并允许写入。将 `source-host` 替换为来源主机。

```bash
rsync -a source-host:/srv/llm-ctl/SGLang/ /srv/llm-ctl/SGLang/
rsync -a source-host:/srv/llm-ctl/vLLM/ /srv/llm-ctl/vLLM/
```

离线迁移时可在来源机器用 `docker save -o images.tar <镜像名>` 导出所需镜像，传输后在目标机器执行 `docker load -i images.tar`。同一镜像标签可能对应不同版本，迁移后请重新核对引擎参数。

## 开发与测试

先用 `./web/start.sh` 完成首次环境初始化。以下命令从项目根目录执行。

```bash
(cd web && npm ci && npm run build)
web/.venv/bin/python -m unittest discover -s web
xvfb-run -a python3 -m unittest test_desktop_close
```

最后一条运行经典版的关窗测试，需要 Xvfb。经典版使用独立日志 `~/.config/llm-ctl/app.log`，可通过 `./desktop/build-tk.sh` 打包为 `llm-ctl-tk-x86_64.AppImage`。经典聊天窗口使用 Ctrl+Enter 发送。

## 回退与卸载

回退前关闭桌面窗口，从同一备份目录恢复 AppImage 和桌面入口到原位置。若独立 Web 后端仍在运行，窗口会继续复用它。

仅卸载 Studio 时，关闭窗口、停止独立服务，再移除下列文件。

- `~/Applications/llm-ctl-x86_64.AppImage`
- `~/.local/share/applications/llm-ctl.desktop`
- `~/.local/share/icons/hicolor/scalable/apps/llm-ctl.svg`

容器、权重、聊天和配置独立保留。需要释放显存时，请在卸载前单独停止模型服务。
