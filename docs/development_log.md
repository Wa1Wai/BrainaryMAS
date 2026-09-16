# BrainaryMAS 开发记录

版本：v1.0  
日期：2026-07-22  
用途：记录项目开发过程，后续可整理进汇报材料、实验报告或答辩 PPT。

---

## 第 1 天：选题与需求分析

开发目标：

确定一个与“AI 多智能体开发及应用”课程契合，同时具备游戏开发方向、商业受众和毕业设计价值的项目选题。

完成内容：

1. 明确项目方向为“基于脑启发认知架构的多智能体 NPC 对话系统”。
2. 明确项目名称为 BrainaryMAS。
3. 明确应用场景为“遗忘之村”游戏 NPC 对话演示。
4. 明确项目受众包括独立游戏开发者、互动剧情工具开发者、AI NPC 教学案例使用者。
5. 明确项目商业化方向包括 AI NPC 插件、剧情对话工具和课程/毕设模板。
6. 明确项目约束：纯软件、低难度、8 天内完成、可在 GitHub 找到相关开源项目作为参考。
7. 初步确定 baseline 对照方案：无记忆固定台词 NPC 与 BrainaryMAS 有记忆 NPC 进行 AB 对比。

阶段成果：

- 完成项目选题。
- 完成课程适配性判断。
- 完成商业价值与毕业设计可行性分析。
- 确定项目核心目标：让 NPC 记得住、会传播、能变化。

---

## 第 2 天：理论基础与系统设计

开发目标：

整理项目理论依据，完成系统总体架构设计，明确 Brainary、BrainMem、SIDE 和提示工程在项目中的位置。

完成内容：

1. 核对 Yang Liu 教授 DBLP 页面，将其作为相关研究背景入口。
2. 明确 Brainary 的项目含义：脑启发 AI 框架，强调感知、记忆、推理、规划、评估、行动等认知模块协同。
3. 明确 BrainMem 的项目作用：为工作记忆、情景记忆、语义记忆三层结构提供理论参考。
4. 阅读并整理 `Semantic Intelligence: A Bio-Inspired Cognitive Framework for Embodied Agents` 的摘要和核心思想，确认 SIDE 框架强调层次化语义认知和语义驱动决策。
5. 设计 BrainaryMAS 总体架构：场景层、智能体管理层、NPC 智能体层、记忆系统层、LLM 对话层、gossip 通信层。
6. 设计 4 个 NPC：铁手、莉莉、老赵、马库斯，并为每个 NPC 指定职业、性格和功能。
7. 设计 Prompt 五大核心要素在项目中的落地方式：Role、Task、Context、Format、Constraints。

阶段成果：

- 完成系统项目设计文档初版。
- 完成理论基础整理。
- 明确 Brainary 与 BrainMem 的区别：Brainary 是认知架构思想，BrainMem 是三层记忆机制参考。
- 明确 SIDE 对项目的作用：支撑世界事实层、语义记忆和语义驱动决策。

---

## 第 3 天：核心代码实现与本地模型接入

开发目标：

完成项目核心代码骨架，实现 NPC 对话、三层记忆、多智能体通信和本地 Qwen2.5 7B 接入。

完成内容：

1. 搭建 Python 项目结构，包括 `brainary_mas`、`memory`、`agent`、`demo`、`utils`、`experiments`、`tests` 等目录。
2. 实现工作记忆 `WorkingMemory`，用于保存当前对话上下文和最近观察。
3. 实现情景记忆 `EpisodicMemory`，用于保存历史 episode 并支持检索。
4. 实现语义记忆 `SemanticMemory`，用于保存玩家声誉、NPC 关系、世界事件和任务模式。
5. 实现统一记忆入口 `MemorySystem`，管理 episode 生命周期和三层记忆协作。
6. 实现 `NPCAgent`，使每个 NPC 拥有独立角色设定和独立记忆。
7. 实现 `AgentManager`，负责 NPC 管理、玩家交互记录和统一调度。
8. 实现 `GossipProtocol`，支持 NPC 之间传播玩家行为信息。
9. 接入本地 Ollama 的 `qwen2.5:7b` 模型，模型目录为 `D:\ollama\models`。
10. 优化 LLM 对话层：降低 temperature、限制输出长度、加入缓存层。
11. 加入对话策略 `DialoguePolicy`，识别地点、日期、房型、价格、任务、记忆回顾等常见意图。
12. 加入轻量事实层，固定老橡树旅店房价、遗忘之村地点和游戏日期，降低模型幻觉。
13. 加入 few-shot 示例，提升 7B 模型中文短句 NPC 对话能力。
14. 修复模型输出末尾多余“莉莉：”等角色标记的问题。
15. 修复 `python main.py --auto` 中 gossip 导入、状态报告编码、演示事件传播等问题。
16. 完成自动演示流程：玩家帮助铁匠后，商人可以通过 gossip 知道该事件并给出更友好回复。

阶段成果：

- `python main.py` 可进入交互对话。
- `python main.py --auto` 可运行自动演示。
- `python main.py --experiment` 可运行 AB 对比实验。
- `python -m tests.test_memory` 单元测试通过。
- 莉莉可以稳定回答地点、日期、房型和房价。
- 铁手帮助事件可以传播给老赵，体现多智能体信息共享。

当前问题与后续任务：

- 当前界面仍是命令行，后续可加入 Gradio 对话框方便展示。
- 当前事实层已迁移到 `brainary_mas/data/world_facts.json`，后续可继续扩展为检索式知识库。
- 当前实验指标较简单，后续需要完善 5 次实验记录和实验报告。
- 当前 NPC 行为仍偏轻量，后续可加入任务系统、物品系统和好感度变化。
