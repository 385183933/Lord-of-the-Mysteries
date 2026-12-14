# 诡秘之主 · MuMu 安魂与自动化引擎

本仓库供受邀成员共同维护。现有安魂脚本可以独立运行，新引擎仍在等待首份录屏分析。

## 运行现有脚本

1. 在 Windows 安装 Python 3.11 和 MuMu 模拟器，启动目标实例并进入廷根主画面。建议横屏 1920×1080、默认 UI 缩放。
2. 打开 [MuMu安魂](安魂脚本/MuMu安魂)，双击 `启动.cmd`。首次启动需联网，依赖安装在本机用户目录。
3. 选中目标实例，先点「只检查识别」。确认识别结果后再开始循环。更新代码前关闭脚本窗口。

详见[使用说明](安魂脚本/MuMu安魂/使用说明.md)。请保留 assets 和 templates 两个图像目录。

## 引擎开发

从[进度](GameAutomationEngine/PROGRESS.md)和[架构](GameAutomationEngine/ARCHITECTURE.md)开始，修改前阅读[工作约定](GameAutomationEngine/AGENTS.md)。录屏原件留在本地，提交分析前检查角色信息和画面隐私。

## 两人协作

接受仓库邀请后，用各自的 GitHub 账号克隆仓库。每次修改从最新 main 创建分支，例如修复识别问题时运行

```sh
git switch main
git pull --ff-only
git switch -c fix/vision
```

修改后用 `git status` 检查文件，按文件添加，执行 `git diff --cached` 复核。提交后用 `git push -u origin HEAD` 推送分支，在 GitHub 发起 Pull Request，写明修改内容、测试环境和结果。请另一位成员检查后合并。

请勿提交账号凭据、个人配置、原始录屏或诊断截图。分享日志和图片前遮挡用户 ID、聊天及本机路径。仓库链接仅发给受邀成员。
