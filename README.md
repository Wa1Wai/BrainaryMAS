# BrainaryMAS

**Brain-Inspired Multi-Agent NPC Dialogue System**

基于脑启发三层记忆架构的多智能体 NPC 对话系统：每个 NPC 拥有独立的工作记忆、情景记忆与语义记忆，通过 Supervisor 调度与 Gossip 通信协作，实现角色独立、信息隔离、上下文感知的游戏 NPC 对话。

![Python](https://img.shields.io/badge/Python-3.10+-blue?logo=python&logoColor=white)
![Dependencies](https://img.shields.io/badge/dependencies-pyyaml%20only-success)
![LLM](https://img.shields.io/badge/LLM-Qwen2.5%20%2F%20Ollama-8A7E4F?logo=huggingface&logoColor=white)
![Tests](https://img.shields.io/badge/tests-200%2B%20passed-brightgreen)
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

### 工程交付

- 零依赖 HTTP API 服务（`ThreadingHTTPServer` 并发处理，根路径自带 HTML 接口文档）
- 200+ 测试用例：pytest 单元测试 + 自定义框架集成测试，一键运行
- AB 对比实验（Baseline vs Brainary），matplotlib 可视化
- 存档系统：多槽位保存/加载，跨会话记忆持久化
- 开发者工具：CLI 调试面板、BrainarySDK（27 方法）、YAML 热重载

## 快速开始

```bash
# 1. 前置条件：Python 3.10+，启动 Ollama 并拉取模型
ollama pull qwen2.5:7b

# 2. 安装依赖（仅 pyyaml）
pip install pyyaml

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

## 测试

```bash
# 一键运行全部 200+ 测试（单元 + 集成 + API）
python main.py --test --all

# 或直接使用 pytest（单元测试部分）
pytest

# 脚本式测试单独运行
python tests/test_api_server.py
python tests/test_one_click.py
```

测试覆盖：记忆层读写正确性、Supervisor 调度逻辑、Gossip 传播条件、任务线状态机、API 合同与异常处理、LLM 集成冒烟。

## 项目结构

```
brainary_mas/
├── agent/           # NPC Agent、Supervisor、Gossip、协作内核、技能注册表
├── memory/          # 三层记忆系统（working / episodic / semantic）
├── demo/            # 游戏场景、任务系统、CLI 交互
├── utils/           # LLM 客户端、游戏日志
├── config/          # 提示工程 YAML、RAG 配置、情绪常量
├── cli/             # 调试面板、测试运行器
├── sdk/             # BrainarySDK（27 方法）
├── data/            # 世界事实数据（world_facts.json）
└── api_server.py    # 零依赖 HTTP API
tests/               # 测试套件（pytest + 脚本式）
experiments/         # AB 对比实验与可视化
docs/                # 设计文档（系统设计、Supervisor 设计、开发日志）
```

设计文档见 [`docs/system_design.md`](docs/system_design.md)、[`docs/supervisor_design.md`](docs/supervisor_design.md)，开发过程迭代记录见 [`docs/development_log.md`](docs/development_log.md)。

## 配置

编辑 [`config.yaml`](config.yaml) 调整模型、NPC 角色、Gossip 参数等：

```yaml
model:
  provider: ollama
  name: qwen2.5:7b
  temperature: 0.35
gossip:
  hearing_radius: 1.6
  personality_spread_chances:
    gossipy: 0.8
    normal: 0.3
    cautious: 0.1
```

提示词模板、Few-shot 示例与 RAG 配置位于 `brainary_mas/config/`，支持热重载。

## 理论基础

- BrainMem: Brain-Inspired Hierarchical Memory for Embodied Agents (arXiv:2604.16331)
- Semantic Intelligence: A Bio-Inspired Cognitive Framework for Embodied Agents (arXiv:2603.29875)
- Brainary: Brain-Inspired Agent Architecture (Yang Liu, NTU)

## License

[MIT](LICENSE)
