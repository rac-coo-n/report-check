# 超声体检报告质检工具

单机批量检查超声体检报告 Excel，通过可配置的本地规则发现字段缺失、格式错误、异常数值和逻辑矛盾，并可选用阿里云百炼 Qwen 进行语义复核。

当前版本：`0.7.3`。本工具用于辅助定位疑似问题，不替代医生审核或医学诊断。

## 主要功能

- 读取 `.xlsx` 和使用 `.xls` 后缀的新版 Excel 日报，自动识别工作表和常见列名；
- 检查必填字段、文本格式、单位、测量值、性别与器官关系及所见/诊断矛盾；
- 支持 cm/mm 换算、范围值和二维/三维尺寸；
- 一份报告可保留多个问题，并按 `PASS / REVIEW / FAIL` 汇总；
- 导出“问题明细”“报告汇总”和可选的“运行异常”工作表；
- 支持纯本地检查，以及本地规则加 Qwen 语义复核。

## 安装与启动

需要 Python 3.11 或更高版本。

```bash
git clone https://github.com/rac-coo-n/report-check.git
cd report-check
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -e .
python main.py
```

Windows PowerShell 激活虚拟环境：

```powershell
.venv\Scripts\Activate.ps1
python main.py
```

安装后也可以直接运行：

```bash
report-qc
```

## 使用方法

1. 选择包含超声报告的 Excel 文件；
2. 选择“仅本地规则”或“本地 + Qwen AI”；
3. 点击“开始检查”并等待处理完成；
4. 打开导出的质检结果进行筛选和复核。

输入文件默认需要以下列：

| 列名 | 要求 |
|---|---|
| 检查所见 | 必须存在 |
| 诊断印象 | 必须存在 |
| 指导医生 | 默认进行行级必填检查 |
| 姓名、性别、HIS患者ID、录入员、检查医生 | 可选 |

科室工作日报用「描述」和「科室小结」提供正文，支持「检查医师」「审核医师」「HIS号」及金额子表头。旧版二进制 `.xls` 可以在 Excel 中另存为 `.xlsx` 后导入。

结果表中的「原始行号」指 Excel 左侧的工作表行号。源表有「行号」列时，其编号单独保存为「表内行号」，可用它在原表第一列回查。

「描述／科室小结」格式默认允许省略正常项。程序重点检查小结与所见的侧别或单双侧范围、明确异常遗漏，以及测量缺值。需要逐器官核对结论时，可在 `config/rules.yaml` 中开启 `department_require_all_organs`。该开关开启后，正常模板的缺项等级由 `department_normal_level` 控制。

程序不会覆盖输入文件。停止批处理后，已完成的结果仍可导出。

## 检查模式

| 模式 | 网络请求 | 说明 |
|---|---|---|
| 仅本地规则 | 无 | 适合日常检查和隐私优先场景 |
| 本地 + Qwen AI | 有条件调用 | 仅对语义候选发送请求，API 失败不影响本地结果 |

本地规则始终先执行。AI 主要复核侧别冲突、阳性与正常结论矛盾、数量不一致和极端录入值。

## 配置 Qwen

在阿里云百炼创建 API Key，然后在界面中填写。也可以使用环境变量：

```bash
export DASHSCOPE_API_KEY='你的密钥'
python main.py
```

API Key 只保存在程序内存中，不写入配置、日志或结果文件。AI 模式会发送标准化性别、检查所见、诊断印象和候选证据，不发送姓名、患者 ID 或医生信息。

使用 AI 模式前，请确认所在机构对报告外发、云服务地域和数据保存的合规要求。

## 修改规则

规则开关、等级、列名别名和数值阈值位于：

```text
config/rules.yaml
```

Qwen 语义复核 Prompt 位于：

```text
prompts/semantic_qc.txt
```

配置会在启动时严格校验。修改规则或 Prompt 后，建议先用界面的“单条调试”验证已知正例和反例。

## 构建可执行文件

安装构建依赖并运行 PyInstaller：

```bash
python -m pip install -e '.[build]'
python -m PyInstaller --noconfirm --clean report_qc.spec
```

打包配置会包含 `config/rules.yaml` 和 `prompts/semantic_qc.txt`。

## 项目结构

```text
main.py                      GUI 启动入口
pyproject.toml               包、依赖和命令配置
report_qc.spec               PyInstaller 打包配置
config/rules.yaml            本地规则与阈值
prompts/semantic_qc.txt      Qwen 语义 Prompt
src/report_qc/               核心源码
```

## 隐私与使用边界

- 不要提交真实报告、质检结果、API Key、`.env` 或日志；
- 本地模式不产生网络请求；
- AI 模式会把部分报告正文发送到配置的 API；
- 质检结果仅供复核，不构成医学诊断。
