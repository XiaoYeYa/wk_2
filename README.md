# MathWeaver (wk-2)

数学概念可视化与教案生成 Web 应用。基于 Flask + SQLite，支持会话、图谱、教案库与用户鉴权。

## 快速启动

```bash
# 安装依赖
pip install -r requirements.txt

# 复制并填写配置(可选,也可通过 .env 配置 LLM)
copy var\settings.json.example var\settings.json

# 启动服务(默认 http://127.0.0.1:5000)
python run.py
```

Windows 可直接双击 `start.bat` 一键启动。

## 重要：每次推送必须包含数据库文件

本项目的业务数据保存在 **`var/mathweaver.db`**（SQLite），包括：

- 用户与登录会话
- 对话与消息记录
- 数学图谱版本
- 教案与题库数据

**每次向 GitHub 推送代码时，务必同时推送最新的数据库文件。** 否则其他协作者或新环境拉取后会出现数据缺失、用户丢失、教案不同步等问题。

### 推送前检查清单

1. 确认本地 `var/mathweaver.db` 存在且为最新状态
2. 执行 `git status`，确保 `var/mathweaver.db` 出现在待提交列表中（未被忽略）
3. 若数据库有变更，与代码一并 `git add` 并提交
4. 推送前可用以下命令确认数据库已被跟踪：

```bash
git ls-files var/mathweaver.db
```

### 推荐推送流程

```bash
git add .
git status   # 核对 var/mathweaver.db 是否在列表中
git commit -m "你的提交说明"
git push
```

### 不应提交的文件

以下文件仍被 `.gitignore` 排除，**不要**强行加入仓库：

| 路径 | 原因 |
|------|------|
| `var/settings.json` | 含 LLM API Key 等敏感配置 |
| `.env` / `.env.local` | 环境变量与密钥 |
| `var/artifacts/` | 运行时生成的产物文件 |

配置请使用 `var/settings.json.example` 与 `.env.example` 作为模板，在本地自行复制填写。

## 项目结构

```
app/          # 后端逻辑(Flask API、存储、教案、动画等)
static/       # 前端页面
var/          # 运行时目录(mathweaver.db 在此,需纳入 Git)
tests/        # 测试脚本
run.py        # 入口
start.bat     # Windows 一键启动
```

## 默认管理员

首次启动若无管理员账号，系统会自动创建：

- 用户名：`admin`（可通过环境变量 `MW_ADMIN_USER` 修改）
- 密码：`admin123`（可通过环境变量 `MW_ADMIN_PASS` 修改）

**部署到公网后请立即修改默认密码。**

## 仓库地址

https://github.com/XiaoYeYa/wk_2.git
