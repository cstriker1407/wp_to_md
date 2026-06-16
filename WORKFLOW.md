# WordPress → Markdown Migration Workflow
# WordPress → Markdown 迁移工作流

## What This Project Does / 项目介绍

This project converts a WordPress backup (`.wpress` format, exported by the
All-in-One WP Migration plugin) into a collection of clean, structured Markdown
files ready for AI-assisted editing and re-publishing on any blog platform.

本项目将 All-in-One WP Migration 插件导出的 WordPress 备份（`.wpress` 格式）转换为
结构化的 Markdown 文件集合，供 AI 逐篇优化后发布到任意博客平台。

---

## Pipeline Overview / 流程概览

```
.wpress file
    │
    ▼  Stage 1+2 · wp_to_posts.py
index.md  (raw Markdown + YAML frontmatter)
    │
    ▼  Stage 3 · wp_to_posts.py  (rule-based, no AI)
index_optimize.md  (cleaned code blocks, fixed lists/headings, archive header added)
    │
    ▼  AI processing  ←  described in this document
abstract.md  +  category.md  +  cover_keywords.md  (AI fills these in)
AI also makes final edits to index_optimize.md
    │
    ▼  gen_covers.py
cover.png  (generated word-cloud cover image)
```

---

## Output Structure / 输出目录结构

```
wp_posts/
  YYYY/
    MM/
      post-slug/
        index.md              Raw Markdown + YAML frontmatter / 原始 Markdown
        index_optimize.md     Rule-cleaned Markdown (AI edits this) / 规则清洗后的 Markdown
        abstract.md           ← AI writes: 2-3 sentence summary / AI 写摘要
        category.md           ← AI writes: single category label / AI 写分类
        cover_keywords.md     ← AI writes: 5-8 keywords / AI 写封面关键词
        cover.png             Auto-generated cover image / 自动生成的封面图
        *.jpg / *.png         Post images copied from uploads/ / 文章配图
```

---

## Scripts / 脚本说明

| Script | Role |
|--------|------|
| `wp_to_posts.py` | Stages 1-3: extract → convert → optimize. Run once per backup file. |
| `gen_covers.py`  | Generate cover images from `cover_keywords.md` files. Run after AI step. |

### Quick start / 快速开始

```bash
# Install dependencies / 安装依赖
pip install markdownify Pillow

# Stage 1-3: unpack and convert / 解包并转换全部文章
python wp_to_posts.py my-site.wpress ./wp_posts --site-name "My Blog"

# Stage 4: generate covers after AI step / AI 处理完后生成封面
python gen_covers.py ./wp_posts --site "My Blog"

# Force-regenerate all covers / 强制重新生成所有封面（关键词更新后使用）
python gen_covers.py ./wp_posts --site "My Blog" --force
```

---

## AI Processing Task / AI 处理任务说明

> This section describes what an AI assistant should do when processing each
> article directory. It can be used as a system prompt or task description for
> any AI tool (Claude Code, GPT-4o, Gemini, etc.).
>
> 以下内容描述 AI 助手逐篇处理文章目录时需要完成的工作，
> 可直接作为任意 AI 工具（Claude Code、GPT-4o、Gemini 等）的系统提示或任务说明。

### Context / 背景

Each article directory contains:  
每篇文章目录包含：

- `index.md` — the original post (WordPress HTML → Markdown conversion, may have
  formatting issues) / 原始文章（HTML 转 Markdown，可能存在格式问题）
- `index_optimize.md` — a rule-preprocessed version (code blocks cleaned, lists
  normalized, archive header added). **This is the file the AI edits.**  
  规则预处理后的版本（代码块已清洗、列表已规范、存档头部已添加）。**AI 编辑此文件。**

### Progress tracking / 进度追踪

A progress file at `scripts/ai_progress.json` tracks processed articles:  
`scripts/ai_progress.json` 记录已处理的文章：

```json
{ "done": ["2015/03/my-first-post", "2015/04/another-post"] }
```

Before starting each session, read this file and skip articles already in `done`.  
After completing each article, append its relative path and write the file back.

每次启动前读取此文件，跳过已完成的文章。  
每篇完成后立即追加相对路径并写回文件。

### Per-article steps / 逐篇处理步骤

**1. Read frontmatter from `index.md` / 读取 `index.md` 的 frontmatter**

Extract: `title`, `date`, `tags`, `categories`.  
提取：`title`（标题）、`date`（日期）、`tags`（标签）、`categories`（分类）。

---

**2. Edit `index_optimize.md` / 编辑 `index_optimize.md`**

The file already has an archive header and a `@[TOC]` placeholder. Make these edits:  
文件已有存档头部和 `@[TOC]` 占位符。进行以下编辑：

- Fix the `@[TOC](…)` placeholder: replace `…` with the actual article title.  
  修正 `@[TOC](…)` 占位符：将 `…` 替换为实际文章标题。
- Fix code block language tags where the auto-detector was wrong:
  - Untagged blocks with clear language signals → add the tag
  - Tags that are clearly wrong (e.g. `sql` on config file content) → correct them
- Fix typos and obvious grammar errors (preserve the original meaning).  
  修正错别字和明显语法错误（保留原意）。
- Ensure H1 headings (`# …`) do not appear in the body. If H1s exist, change
  them to H2 (`## …`).  
  正文中不出现 H1 标题；如有 `# …`，改为 `## …`。
- Wrap standalone note/warning/tip paragraphs in `>` blockquotes.  
  注意/警告/提示类段落用 `>` blockquote 包裹。

---

**3. Write `abstract.md` / 写 `abstract.md`**

- Plain text, 2-3 sentences. / 纯文本，2-3 句话。
- Describe what the article covers or what problem it solves.  
  描述文章内容或解决的问题。
- Do not start with "This article" / "本文" — describe the content directly.  
  不要以「本文」或「This article」开头，直接描述内容。
- No Markdown formatting. / 不含 Markdown 格式。

---

**4. Write `category.md` / 写 `category.md`**

Choose **exactly one** category. The file must contain only the category name,
nothing else.  
选择**一个**分类，文件内容仅为分类名称，无其他内容。

Adapt this example list to your target publishing platform's taxonomy:  
根据目标发布平台的分类体系调整此示例列表：

```
Linux / DevOps
C / C++
Android
Embedded / Kernel
Java
Python
Networking / Security
Game Development
Web Development
Algorithms & Data Structures
Hardware / IoT
Notes / Miscellaneous
```

---

**5. Write `cover_keywords.md` / 写 `cover_keywords.md`**

- 5-8 keywords, one per line, no blank lines.  
  5-8 个关键词，每行一个，无空行。
- Choose the most representative technical terms for the article.  
  选最能代表文章技术主题的词。
- Mix Chinese and English if appropriate. / 中英文均可混用。
- Do **not** include the article title as a keyword.  
  **不要**将文章标题作为关键词。

Example / 示例：

```
Linux
动态链接库
dlopen
dlsym
共享库
运行时加载
```

---

**6. Mark as done / 标记已完成**

Append the article's relative path (e.g. `2019/07/dlopen-dlsym-dlclose`) to the
`done` list in `scripts/ai_progress.json` and write the file back.

将文章相对路径（如 `2019/07/dlopen-dlsym-dlclose`）追加到
`scripts/ai_progress.json` 的 `done` 列表并写回文件。

---

## Batch Size Recommendation / 每次处理量建议

Process **20-30 articles per session**. Long sessions risk context-window overflow
and reduced output quality. The progress file ensures you can resume exactly where
you left off.

每次会话建议处理 **20-30 篇**。会话过长会导致上下文窗口溢出、输出质量下降。
进度文件确保下次可以从中断处精确续传。
