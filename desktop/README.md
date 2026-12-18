# Poker AI Lab 本地工作台

版本 0.4 适用于 Windows 10/11 x64。将 PokerAILab.exe 放到桌面，双击会在默认浏览器打开本机工作台。无需管理员权限、GitHub、Python 或 Node.js。程序未签名。若系统安全策略阻止运行，请改用单文件 PokerAILab.html，无需关闭任何保护。

## 验证和协作

- “运行本地验证”在浏览器重算 1,002 个摊牌样本，并且执行 10,000 轮 Kuhn CFR+。参考答案来自构建时的 PokerKit。工作台展示的是项目进度快照，不能进行真钱游戏、在线辅助或自主后台训练。
- 在“Claude 协作”预览 R02。Windows 版支持本机已登录的官方 claude.exe。检测到文件不表示已登录。只有主动确认才调用 Claude Code，需联网，使用本机已有的登录或 API 配置，可能消耗配额或产生费用。仅将固定任务发到标准输入，不把个人笔记或牌谱作为输入。请先查看本机的 Claude 服务及计费设置。也可以复制或保存任务，再手动粘贴或导入回复。
- 成功保存的意见和最近一份验证结果存在 %LOCALAPPDATA%\PokerAILab\review.json。使用右上角退出键关闭程序。关闭浏览器后约 10 分钟无活动会自动停止本地服务。建议只启动一个实例。重要记录请及时导出备份，新记录会替换旧记录。
- 单文件版可直接用 Edge 或 Chrome 打开，无后台程序，使用浏览器本地存储，不能直接启动 Claude Code。两版不自动同步。将回复导出为 Markdown 后即可用于独立复核。
- 桌面程序仅在 127.0.0.1 的随机端口服务。工作台不自动连接 GitHub、Codex 或真实牌桌。左侧“导出项目源码”保存内置的研究项目快照。

## 构建说明

本目录保留已生成的 PokerAILab.html、review.txt 和 Windows 图标资源。进入本目录，在 Go 环境中执行以下命令即可交叉编译 Windows x64 程序。

```sh
GOOS=windows GOARCH=amd64 go build -trimpath -ldflags="-s -w -H windowsgui" -o PokerAILab.exe .
```

要重新生成 HTML，请在 Git 项目根目录准备 lab/requirements.txt 依赖与 Pandoc，进入 desktop/ 运行 python assemble.py。它会读取当前核心项目并内置最新提交的源码快照。Linux 构建用于本地验证，输出本地页面 URL，只有设置 LAB_TEST_CLI 时才会调用指定的测试替身。
