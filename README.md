# bettergi-jianpu（BetterGI 简谱扒谱工作流 Skill）

把**数字简谱**（图片、PDF 或专栏数字谱文本）复原为 [BetterGI](https://github.com/babalae/better-genshin-impact) 风物之诗琴/谐律诗琴可直接导入的 `type: midi` 曲谱 JSON，并渲染试听 WAV。

本 Skill 按 Agent Skills 标准组织（根目录 `SKILL.md` + `scripts/` + `references/` + `assets/`），可直接用于 **WorkBuddy**、Claude Code 等支持 Skill 目录的智能体，也可以当作一套独立的 Python 命令行工具使用。

## 工作流概览

```text
链接 / 原图 / PDF
      │
      ▼
1. 取谱与正文 ── fetch_source.py（B站 opus 内嵌 state 绕 -352 风控 / 米游社 getPostFull）
      │
      ▼
2. 结构与短版设计（调号、拍号、变速、声部行、前奏/主歌/副歌/rap 边界、<2:00 时长预算）
      │
      ▼
3. 切分高清块 ── slice_jianpu.py（自动小节线检测、跨行拼接对齐、跳段选段与重编号、zip）
      │
      ▼
4. Gemini / 多模态模型转录 ── AI转录提示词_模板.md + 人工逐像素校准样例（每张 2 小节 → 1 个 JSON）
      │                                  └─ probe_jianpu_dots.py 像素级核对八度点 / 附点 / 减时线
      ▼
5. 校验与合并 ── ai_import.py（sum=16、pos 连续、八度列表等长、C3–B5 音域、变拍、unit:12）
      │
      ▼
6. 构建曲谱 ── build_score.py（显式琶音白名单 + 50ms ms 级滚奏、跨小节灰音延音合并、*bpm 变速、三连音精确等分）
      │
      ▼
7. 试听渲染 ── render_json.py（支持变速的正弦谐波合成 WAV）→ BetterGI 导入 JSON + 试听交付
```

## 安装

### 方式一：作为 WorkBuddy / Claude Code Skill 使用

把整个仓库克隆到用户级 Skill 目录，目录名保持 `bettergi-jianpu`：

```bash
# WorkBuddy（Windows 示例）
git clone https://github.com/lizhikeer/bettergi-jianpu.git "$USERPROFILE/.workbuddy/skills/bettergi-jianpu"

# WorkBuddy / Claude Code（macOS / Linux）
git clone https://github.com/lizhikeer/bettergi-jianpu.git ~/.workbuddy/skills/bettergi-jianpu
# Claude Code 也可放：
git clone https://github.com/lizhikeer/bettergi-jianpu.git ~/.claude/skills/bettergi-jianpu
```

也可以从 [Releases](https://github.com/lizhikeer/bettergi-jianpu/releases) 下载 `bettergi-jianpu.zip`，解压到 `~/.workbuddy/skills/`（解压后应包含 `bettergi-jianpu/SKILL.md`）。

Python 依赖：

```bash
pip install numpy pillow
# 如需处理 PDF 矢量简谱：
pip install pymupdf
```

### 方式二：纯脚本使用（不装 Skill）

直接克隆本仓库，在命令行运行 `scripts/` 下的脚本即可。

## 快速上手（命令行示例）

```bash
S=./scripts

# 1) 抓原图和正文（B站 / 米游社链接都支持；B站遇 -352 可加 --cookie "SESSDATA=..."）
python $S/fetch_source.py "https://www.bilibili.com/opus/883093813513420919" --out ./sources/诀别书
python $S/fetch_source.py "https://www.miyoushe.com/ys/article/20505335" --out ./sources/鸟之诗

# 2) 短版选段切图：取原谱 1-8、20-52、67-69 小节，重编号 n=1..44，放大 3 倍
python $S/slice_jianpu.py --images 简谱_1.png 简谱_2.png 简谱_3.png 简谱_4.png \
  --out 简谱分块 --select "1-8,20-52,67-69" --relabel --prefix n --scale 3.0 --zip

# 3) 按 assets/AI转录提示词_模板.md 写好提示词（含人工校准 JSON），用 Gemini 等模型逐块转录，
#    把每张返回的 JSON 存为 简谱分块/<同名>.json，然后校验合并：
python $S/ai_import.py ./简谱分块

# 4) 复制 assets/build_config_模板.json 改好 src/out/bpm/arp/tempo_changes 后构建并渲染试听
python $S/build_score.py --config build_config.json
python $S/render_json.py out.json 试听.wav
```

## 核心设计经验（为什么这样设计）

- **琶音白名单 + 毫秒级间隔**：游戏内琶音若间隔只有十几毫秒听起来像齐奏炸音；只有左侧带竖向波浪线的和弦才进 `arp`，默认每音 **50ms** 从低到高滚奏，普通柱式和弦绝不错开。
- **灰色延音三重规则**：小节开头 pos=0 灰音进 `gray` 交给 `merge_cross_ties` 跨小节延长上小节末音并消除二次击键（支持和弦与低音）；小节内相邻同音灰音并入前音 `dur`；跨其它音的内部保持灰音保留原 `pos` 防时间轴塌陷。跳段拼接用 `no_tie_before` 防止跨缝误合并。
- **选段重编号与小节线智能切分**：跨行相邻小节自动拼接并按小节线纵向对齐（三行数字不会错位）；原谱号跳变处自动断成单块，不把两段头尾拼进一张图。
- **文本数字谱只作交叉参考**：很多作者的「数字谱 / 键盘谱」会省略纯延音小节，行数与原谱小节不一一对应；本工作流坚持图片简谱为准、文本谱核对音高与八度。

## 目录结构

```text
bettergi-jianpu/
├── SKILL.md                         # Skill 主说明（触发描述 + 7 步标准流程）
├── assets/
│   ├── AI转录提示词_模板.md          # Gemini 转录提示词模板（含灰音三情况、琶音标注、校准位）
│   └── build_config_模板.json        # build_score.py 外部配置模板
├── references/
│   └── 踩坑与校验手册.md             # 键位映射表、版式分类、延音/琶音/八度坑点与像素核对技巧
└── scripts/
    ├── fetch_source.py              # B站/米游社抓图与正文
    ├── slice_jianpu.py              # 小节线检测、切分、拼接对齐、短版重编号
    ├── probe_jianpu_dots.py         # 像素 ASCII / 连通域探针（核对八度点与减时线）
    ├── ai_import.py                 # 分块 JSON 校验与合并
    ├── build_score.py               # 合并 JSON → BetterGI type:midi JSON
    ├── render_json.py               # BetterGI JSON → 试听 WAV
    └── text_score_to_notes.py       # 无图数字谱文本 → BetterGI JSON（快速预览/核对）
```

## License

MIT
