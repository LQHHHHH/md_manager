# Markdown Vault

本地 Markdown 管理应用（macOS 也可用），支持多目录扫描、全文检索、标签管理、预览与编辑、AI 分类与分组视图。**不会移动或修改你的文件路径**，标签和分类都存本地数据库。

## 功能概览
- 多目录扫描（只读取 `.md/.markdown/.mdown/.mkd`）
- 全文搜索（标题/内容/标签/分类）
- 标签系统（不会写回到文件）
- Markdown 预览/编辑（Preview / Edit / Split）
- 分组列表（按 Category 折叠）
- AI 分类（SiliconFlow DeepSeek）
- 主题切换（Dark / Light / Sepia）
- 侧边栏/标题区可折叠

## 环境要求
- macOS / Linux / Windows
- Python 3.9+（建议 3.10+）

## 安装与运行
```bash
cd /Users/lqh/Downloads/code_revise/md_manager
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
python app.py
```
打开浏览器访问：`http://127.0.0.1:5178`

## 使用指南
### 1. 设置扫描目录
左侧 `Library Paths` 中填写多个路径（每行一个），点击 `Set Paths`。

### 2. 搜索与分组
- 顶部搜索框支持：标题 / 内容 / 标签 / 分类（Category / Category Code）
- 列表默认按 Category 分组，可点击分组标题折叠/展开

### 3. 标签
- 点击文档后可在右侧添加/删除标签
- 标签存储在本地数据库，不会写回文件

### 4. 编辑与预览
- Preview：仅预览
- Edit：仅编辑
- Split：左右分屏（支持滚动同步）

### 5. AI 分类（api）
在左侧 `AI Classify` 填写 (我用的siliconflow deepseek-v3)：

- **Base URL**: `https://api.siliconflow.cn/v1`
- **Model**: `deepseek-ai/DeepSeek-V3`
- **API Key**: 你的 SiliconFlow Key

点击 `Save AI` 后可以：
- `AI Classify`（单篇）
- `Classify All`（全部分类，支持进度条）
- 勾选 `Only unclassified`：只分类未分类文件

> 注意：AI 会读取文件内容并发送到 SiliconFlow 接口。

## 数据存储
本地数据默认存于：
- `md_manager/data/index.sqlite`
- `md_manager/data/config.json`

不会修改 Markdown 文件本身。

## 配置项（可选）
可在 `md_manager/data/config.json` 修改：
- `scan_interval_sec`：扫描间隔
- `auto_tag`：自动标签行为
- `ai`：AI 分类相关设置（如 tags 数量等）

## 项目结构
```
md_manager/
  app.py
  templates/
  static/
  data/
  requirements.txt
  README.md
```

