# 多人维护同一个脚本

使用 Python 3.11 和 Git 2.38 以上版本，在仓库根目录运行命令。每人使用自己的克隆和 GitHub 账号。首次克隆后执行下面的命令启用本地推送保护。已有自定义 hooks 的成员请先合并自己的规则。

```sh
git config --local core.hooksPath .githooks
```

## 开工与分工

先在 GitHub Issues 写明脚本、要改的函数、素材和负责人。识别维护者主要改 vision.py 与模板，流程维护者主要改 workflow.py，设备和界面维护者负责 mumu.py 与 app.py。两人需要改同一函数或 PNG 时，先约定合并次序，后一个任务同步后再改。涉及接口变更时写明参数、返回值和兼容方式。

关闭运行中的脚本。把 alice 换成自己的账号，vision 换成任务名。每个任务从远端 main 开始。

```sh
python 工具脚本/协作/team.py start anhun/alice/vision
```

## 提交与复核

按实际修改选择文件，避免把其他人的未完成工作一起提交。

```sh
git status
git add -- 安魂脚本/MuMu安魂/vision.py
git diff --cached
git commit -m "改进主画面识别"
python 工具脚本/协作/team.py publish
```

publish 先获取 main 并预演合并，再合入当前任务分支、检查 Python 语法和差异、普通推送。它不会替你提交本地修改。到 GitHub 创建以 main 为目标的 Pull Request，说明实测场景，请另一位成员复核。合并前若 main 更新，重新执行 publish 并复测。语法检查不能发现所有行为冲突。

## 获取其他人的优化

在当前任务分支执行 sync 可合入主线。在自己的任务合并后，切回 main 再同步。每次开始新的工作前也应同步。

```sh
git switch main
python 工具脚本/协作/team.py sync
```

主线仅快进更新。工作区有未提交文件时工具会停止。任务分支预演出现冲突时工作文件保持原样。与另一位维护者确认方案后，在任务分支执行 `git merge origin/main`，逐处解决冲突并测试，再按文件添加、提交和 publish。需要撤销正在进行的手动合并时执行 `git merge --abort`。不要强推或直接覆盖对方的文件。

本地钩子会阻止向 main 推送，并检查任务分支是否包含本地已获取的 origin/main。每份克隆都需单独启用，GitHub 网页操作不受它限制。不要在仓库里存储密钥或分享账号。
