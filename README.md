# 星野梦美 QQ 聊天机器人

一个 Windows 上运行的 Python 聊天机器人，包含桌面聊天窗口和 QQ 群连接器。支持日常闲聊、时间天气、联网搜索、天文知识、群友笔记和本地图片识别。

## 运行

需要 Python 3.10 或更高版本。打开 PowerShell，在项目目录运行以下命令。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe desktop.py
```

要连接 QQ 群，在项目目录运行以下命令，再按窗口提示输入自己的 QQ 开放平台 AppID 和 AppSecret。

```powershell
.\.venv\Scripts\python.exe qq_chat.py
```

也可以直接启动 `星野梦美聊天.exe` 或 `QQ群连接器.exe`。程序首次运行会在本地创建 SQLite 知识库。

仓库附带 Windows 模型运行程序和许可证。自由对话和图片理解需要将 GGUF 权重下载到对应的 `本地模型` 和 `视觉模型` 目录。模型下载来源及设置见[使用指南](使用指南.txt)。

## 许可证

本项目原创源码和文档采用 [MIT 许可证](LICENSE)。随附的第三方运行库按各自的许可证分发，许可文件见 `本地模型`、`视觉模型` 及 [LLVM OpenMP 运行库许可证](THIRD_PARTY_LLVM_OPENMP_LICENSE.txt)。星野梦美的原作角色及相关权利由各自权利人持有。
