# BrainaryMAS

**Brain-Inspired Multi-Agent NPC Dialogue System**

基于脑启发三层记忆架构的多智能体 NPC 对话系统：每个 NPC 拥有独立的工作记忆、情景记忆与语义记忆，通过 Supervisor 调度与 Gossip 通信协作，实现角色独立、信息隔离、上下文感知的游戏 NPC 对话。

![CI](https://github.com/Wa1Wai/BrainaryMAS/actions/workflows/ci.yml/badge.svg)
![Python](https://img.shields.io/badge/Python-3.10+-blue?logo=python&logoColor=white)
![Dependencies](https://img.shields.io/badge/runtime%20deps-PyYAML-success)
![LLM](https://img.shields.io/badge/LLM-Qwen2.5%20%2F%20Ollama-8A7E4F?logo=huggingface&logoColor=white)
![License](https://img.shields.io/badge/license-MIT-lightgrey)

---

## 架构总览

```mermaid
flowchart TB
    P[玩家 / 外部客户端] -->|输入| SUP

    subgraph SUP [Supervisor · AgentManager]
        RT[输入路由] --> EP[Episode 生命周期管理]
        GO[Trigger Gossip 传播]
    end

    SUP --> NPC1[NPC · 铁手]
    SUP --> NPC2[NPC · 莉莉]
    SUP --> NPC3[NPC · 老赵 / 马库斯]

    subgraph MEM [每个 NPC 独立持有]
        WM[Working Memory<br/>当前对话上下文 · 情绪 · 目标]
        EM[Episodic Memory<br/>历史交互 · 激活度衰减 · JSONL 持久化]
        SM[Semantic Memory<br/>实体聚合 · 声誉 · 世界事件 · JSON]
    end

    NPC1 -.包含.- MEM
    NPC2 -.包含.- MEM
    NPC3 -.包含.- MEM

    NPC1 & NPC2 & NPC3 -->|感知 → 记忆 → 决策 → 回应| LLM[Ollama · qwen2.5:7b<br/>本地推理 · 带缓存与坏回复过滤]
    NPC1 <-.Gossip 二次传播.-> NPC2
    NPC2 <-.空间距离 + 听觉半径.-> NPC3
    LLM --> FACTS[确定性知识层<br/>world_facts.json]
```

**每轮对话的完整循环**：NPC 感知输入 → 检索自己的三层记忆 → 结合人设与记忆由 LLM 生成回应 → 输出并写回记忆。Supervisor 决定谁在何时发言；Gossip 让信息在 NPC 社会中扩散、变形。

## 核心特性

### 三层记忆架构

| 层级 | 说明 | 持久化 |
|---|---|---|
| Working Memory | 当前对话上下文、情绪、目标 | 否 |
| Episodic Memory | 历史交互记录，激活度衰减 | JSONL |
| Semantic Memory | 实体聚合、声誉、世界事件、任务模板 | JSON |

每个 NPC 独立持有自己的 MemorySystem 实例，**不共享全局上下文**——记忆隔离是本系统的核心设计。

### 多 Agent 协作

- **Supervisor（AgentManager）**：路由玩家输入、触发 Gossip 传播、管理 episode 生命周期
- **协作内核（CollaborationKernel）**：五环节循环——分解 → 路由 → 执行 → 汇总 → 复核
- **Gossip 协议**：两种信息共享模式
  - 抽象传播：社交网络内即时传播
  - 真实传播：空间距离感知 + 听觉半径 + 社交亲密度 + 八卦性格 + 延迟投递 + 二次传播 + 消息过期遗忘
- **QuestSystem**：确定性任务线状态机，带步骤验证、重定向、冲突锁（threading.Lock）
- **SkillRegistry**：角色技能边界管理，越界请求自动 handoff

### 对话策略

- 意图分类：greeting / question / quest / dining / trade / equipment 等
- 关键词优先匹配：避免泛化 intent 遮蔽精确关键词
- 确定性知识层：房价、菜单、装备价格从 `world_facts.json` 检索，不依赖 LLM 的事实记忆
- LLM 增强：Ollama `qwen2.5:7b` 生成自然对话，带响应缓存与坏回复过滤
- 成本控制：问候、价格、任务、商店等意图走确定性策略，不调用 LLM；只有开放式提问才真正推理（本机 qwen2.5:7b 实测单次 2–6 秒）

### 工程交付

- 零依赖 HTTP API 服务（`ThreadingHTTPServer` 并发处理，根路径自带 HTML 接口文档）
- 分层测试：68 个 pytest 用例 + 186 个脚本式检查项（API 114 / 一键流程 72），CI 自动运行
- 确定性记忆探针评估（跨会话召回、记忆隔离、持久化、检索延迟），不依赖 LLM 即可复现
- 端到端记忆对照实验（唯一变量为是否启用三层记忆），带 matplotlib 可视化
- 存档系统：多槽位保存/加载，跨会话记忆持久化
- 开发者工具：CLI 调试面板、BrainarySDK（27 方法）、YAML 热重载

## 快速开始

```bash
# 1. 前置条件：Python 3.10+，启动 Ollama 并拉取模型
ollama pull qwen2.5:7b

# 2. 安装依赖（运行时只有 PyYAML，其余均为标准库）
pip install -r requirements.txt

# 开发/测试依赖（pytest、matplotlib）
pip install -r requirements-dev.txt

# 3. 运行
python main.py            # 交互模式（继续上次存档）
python main.py --new      # 全新开始
python main.py --auto     # 自动演示（任务线 + Gossip 端到端）
python main.py --realistic --auto  # 真实传播模式演示

# HTTP API 服务（端口 8080）
python main.py --api

# API 服务 + CLI 调试面板
python main.py --api --debug

# 仅 CLI 调试面板（连接已运行的服务器）
python main.py --monitor
```

> 不启动 Ollama 也能运行：系统会检测模型可用性，不可用时自动退回模板对话，测试与探针评估均不依赖 LLM。

## 测试

测试按对象分层统计，各层口径不同，**不相加后统称为"测试数"**：

| 层级 | 对象 | 命令 | 当前结果 |
|---|---|---|---|
| pytest 用例 | `tests/test_*.py` 中被 pytest 收集的 test_ 函数 | `python -m pytest -q` | 68 / 68 通过 |
| 脚本式检查项 · API | 自定义框架的断言（不是 pytest 用例） | `python tests/test_api_server.py` | 114 / 114 通过 |
| 脚本式检查项 · 一键流程 | 同上 | `python tests/test_one_click.py` | 72 / 72 通过 |
| 入口检查 | 演示入口能否正常退出 | `python main.py --auto` | 通过 |
| 记忆探针评估 | 确定性指标，不调用 LLM | `python -m experiments.eval_memory_probes` | 见下节 |

```bash
# 一键分层报告（推荐）
python run_all_tests.py

# 只跑 pytest 与探针评估
python run_all_tests.py --quick
```

测试覆盖：记忆层读写与检索、Supervisor 调度、Gossip 传播条件、任务线状态机、API 合同与异常处理、LLM 集成冒烟（模型不可用时自动跳过）。

## 记忆探针评估

`experiments/eval_memory_probes.py` 用 8 条事实探针 + 10 条干扰会话，量化"记忆是否真的工作"，全程不调用 LLM，结果可复现：

| 指标 | 结果 | 说明 |
|---|---|---|
| 跨会话事实召回 recall@3 | **1.0**（8/8） | 先在会话 A 告知事实，结束会话后用自然语言提问 |
| 修复前算法 recall@3 | 0.125（1/8） | 同一批数据上的对照，见下方修复记录 |
| 无记忆对照 | 0.0（0/8） | 全新 MemorySystem |
| 记忆隔离率 | 1.0 | 只告诉 NPC A 的事实不出现在 NPC B 的任何记忆中 |
| 重启后 recall@3 | 1.0（8/8） | 重新构造 MemorySystem，验证 JSONL 持久化 |
| 平均检索延迟 | 约 188 ms（语义）/ 约 0.06 ms（纯 n-gram） | 18 条 episode 规模，语义模式含 embedding 调用 |

同义表达探针（事实"我每次来都点一份炖肉" vs 提问"我平时喜欢吃什么"）在纯字符 n-gram 下无法召回，由下节的语义向量检索解决；**未安装向量模型时该项回落为 0.875（7/8）**。

### 语义向量检索（可选）

`brainary_mas/memory/vector_store.py` 在 n-gram 完全未命中时，用 Ollama embedding 的余弦相似度补救同义表达：

```bash
ollama pull bge-m3        # 中文向量模型（对话模型 qwen2.5:7b 不支持 embedding）
```

- 模型名、阈值配置在 `config.yaml` 的 `model.embedding_name` / `model.semantic_threshold`；
- 向量用标准库存储（JSON）与计算（余弦相似度），不引入 numpy / faiss；
- **未安装向量模型时自动回退到纯 n-gram**，离线、CI 与现有测试行为完全不变。

实测（bge-m3，1024 维）相似度分布——同义 0.69–0.78，无关 0.42–0.45，阈值 0.6 留有明显间隔：

| 文本对 | 余弦相似度 |
|---|---|
| 我养过一只叫灰风的小狗 ↔ 我养过什么宠物 | 0.776 |
| 我的生日是霜月十七 ↔ 我的生日是哪一天 | 0.771 |
| 我每次来都点一份炖肉 ↔ 我平时喜欢吃什么 | 0.687 |
| 我每次来都点一份炖肉 ↔ 集市的麦酒涨价了（无关） | 0.452 |

**向量文本只取玩家原话**。完整 episode 文本里的任务描述（"与玩家的一次对话"）和 NPC 模板回复（"嗯。"）会稀释语义：同一查询对完整文本只有 0.597（低于阈值），只取玩家原话则是 0.687，同时无关 episode 从 0.468 降到 0.433。

> 环境提示：在启用 Vulkan 后端（`OLLAMA_VULKAN=true`）的机器上，Ollama 的 embedding 会报
> `llama-server process has terminated: exit status 5`。改用 CPU 后端启动即可：
> `OLLAMA_VULKAN=false ollama serve`。

### 修复记录（探针驱动）

探针在开发中暴露了三个真实缺陷，均已修复并有对照数据：

1. **长期记忆被过早剪枝**（影响最大）。`activation_decay_rate=0.5` + `prune_threshold=0.05` 的组合使保留窗口只有约 5 个 episode，每泛化一次就清空更早的记忆——写入 18 条会话后只剩 7 条。现改为 `0.05 / 0.005`（窗口约 90 个 episode），并为 `prune()` 增加 `keep_recent` 保护最近 20 条。
2. **情景记忆的中文检索失效**。`query.split()` 把中文整句当成一个词项，几乎不会命中，检索退化为纯激活度排序。现与语义层统一为"英文数字按词 + 中文去停用字的单字与双字 gram"。
3. **打分把相关性与激活度线性相加**（`0.6*activation + 0.4*match`），新写入的无关记录凭更高激活度就能压过更早但相关的记录。现改为分层打分：命中的记录恒排在未命中之前，层内按 `match + 0.25*activation` 排序。

此外修复了三处工程问题：打工与购买分支提前 return 导致这类对话不写入三层记忆（NPC 被问"我刚才说了什么"时答不上来）；`run_all_tests.py` 调用了 `main.py` 中并不存在的 `--experiment` / `--experiment3` 参数；玩家问自己的事时记忆回忆被通用世界知识遮蔽（见下节）。

## 端到端记忆对照实验

`experiments/run_comparison.py` 衡量"记忆在完整对话链路上是否起作用"。唯一变量是**是否启用三层记忆**（`GameScenario.switch_mode`），每个探针使用独立的临时记忆目录，避免探针之间互相污染：

| 指标 | Baseline（无记忆） | Brainary（三层记忆） |
|---|---|---|
| 跨会话事实召回 | 0.0（0/6） | **1.0（6/6）** |
| 情景记忆条数 | 0 | 6 |
| 平均响应延迟 | 约 0.04 ms | 约 3.0 ms |

```bash
python main.py --experiment         # 确定性模式，可复现
python main.py --experiment --llm   # 用 Ollama 生成回复
python main.py --visualize          # 文字对比 + PNG 图表
```

玩家问自己的事时（含"我"且带疑问语气），检索到的相关情景记忆优先于确定性世界知识层——否则"我妹妹在哪里工作"会被回答成村庄地理。这一改动把该实验的召回从 5/6 提升到 6/6。

> 这项实验早期版本的三个指标都不可靠（中文按空格分词的"回应多样性"恒接近 1.0、"个性化"是固定关键词命中率、Baseline 还被 `set_fixed_dialogue` 额外削弱），已整体重写。

## 已知限制

- **语义检索依赖本地向量模型**：未执行 `ollama pull bge-m3` 时自动回退到字符 n-gram，同义表达无法召回（探针 recall@3 回落为 0.875）。语义模式下单次检索约 188 ms（含 embedding 调用），比纯 n-gram 的 0.06 ms 慢三个数量级。
- **向量模型必须在 CPU 后端运行**：启用 Vulkan 时 Ollama 的 embedding 会崩溃（见语义检索一节的环境提示）。
- **个人记忆优先只在确定性回复层生效**：LLM 模式下由模型依据 prompt 中的记忆自行决定是否复述。
- **`api_server.py` 已从约 2150 行拆到 424 行**（HTML 模板外置到 `brainary_mas/web/templates/`），但路由与业务调用仍在同一文件，尚未按资源拆成独立模块。
- **`config.yaml` 只有部分段落生效**：`model`（含 embedding 配置）与 `gossip.hearing_radius` / `gossip.max_pending_age` 已接入；`npcs`、`village`、`prices`、`social_affinities` 及 gossip 的其余键仍由代码内置，改配置不生效（详见 `brainary_mas/config/settings.py`）。
- **业务锁只保证写入正确性**，不是并发性能优化；未做压测。

## 项目结构

```
brainary_mas/
├── agent/           # NPC Agent、Supervisor、Gossip、协作内核、技能注册表
├── memory/          # 三层记忆系统（working / episodic / semantic）+ 可选语义向量检索
├── demo/            # 游戏场景、任务系统、CLI 交互
├── utils/           # LLM 客户端、游戏日志
├── config/          # 提示工程 YAML、RAG 配置、情绪常量、config.yaml 加载
├── cli/             # 调试面板、测试运行器
├── sdk/             # BrainarySDK（27 方法）
├── data/            # 世界事实数据（world_facts.json）
├── web/templates/   # 前端页面与调试面板的 HTML 模板
└── api_server.py    # 零依赖 HTTP API（路由与业务调用）
tests/               # 测试套件（pytest 用例 + 脚本式检查项）
experiments/         # 记忆探针评估、端到端对照实验与可视化
docs/                # 设计文档（系统设计、Supervisor 设计、开发日志）
requirements.txt     # 运行时依赖
requirements-dev.txt # 测试与可视化依赖
.github/workflows/   # CI（pytest + 探针评估，Python 3.10 / 3.12）
```

设计文档见 [`docs/system_design.md`](docs/system_design.md)、[`docs/supervisor_design.md`](docs/supervisor_design.md)，开发过程迭代记录见 [`docs/development_log.md`](docs/development_log.md)。

## 配置

编辑 [`config.yaml`](config.yaml) 调整模型与 Gossip 参数：

```yaml
model:
  provider: ollama
  name: qwen2.5:7b
  base_url: http://localhost:11434
  timeout: 60
  max_tokens: 256        # 单次回复上限，128 时偶尔在句末截断
  temperature: 0.35
  top_p: 0.85
  embedding_name: bge-m3 # 语义检索用的向量模型（需 ollama pull bge-m3）
  semantic_threshold: 0.6  # 余弦相似度达到该值才算语义命中
gossip:
  hearing_radius: 1.6    # 真实传播模式的听觉半径
  max_pending_age: 12    # 待投递消息超过此轮数后过期遗忘
```

**已生效**：`model` 全部键、`gossip.hearing_radius`、`gossip.max_pending_age`（由 `brainary_mas/config/settings.py` 加载，文件缺失或写坏时回退到内置默认值）。

**尚未生效**：`npcs`、`village`、`prices`、`social_affinities`，以及 `gossip.personality_spread_chances` / `location_multipliers` / `importance_delays`——这些仍由 `brainary_mas/demo/scenario.py` 与 Gossip 协议内部逻辑决定，改配置不会影响行为。

提示词模板、Few-shot 示例与 RAG 配置位于 `brainary_mas/config/`，支持热重载。

## 理论基础

- BrainMem: Brain-Inspired Hierarchical Memory for Embodied Agents (arXiv:2604.16331)
- Semantic Intelligence: A Bio-Inspired Cognitive Framework for Embodied Agents (arXiv:2603.29875)
- Brainary: Brain-Inspired Agent Architecture (Yang Liu, NTU)

## License

[MIT](LICENSE)
