import os
import sys
from dataclasses import dataclass
from typing import List, Optional

from dotenv import load_dotenv
from github import Github, Auth
from crewai import Agent, Task, Crew, LLM
from crewai.tools import tool

import os
from datetime import datetime

def save_report(result, repo_name="requests"):
    """将分析报告保存为 Markdown 文件"""
    report_dir = "reports"
    os.makedirs(report_dir, exist_ok=True)

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    filename = f"{repo_name}_architecture_{timestamp}.md"
    filepath = os.path.join(report_dir, filename)

    content = result.raw if hasattr(result, 'raw') else str(result)

    with open(filepath, "w", encoding="utf-8") as f:
        f.write(content)

    print(f"\n📄 报告已保存：{filepath}")
# ======================
# 基础配置
# ======================
os.environ["CREWAI_DISABLE_TELEMETRY"] = "true"
load_dotenv()

# 初始化 GitHub 客户端
GITHUB_TOKEN = os.getenv("GITHUB_TOKEN")
if not GITHUB_TOKEN:
    print("❌ 错误：请设置 GITHUB_TOKEN 环境变量（从 GitHub Settings → Developer settings 获取）")
    sys.exit(1)

auth = Auth.Token(GITHUB_TOKEN)
g = Github(auth=auth)

# LLM 配置（适配 DeepSeek / OpenAI 兼容接口）
llm = LLM(
    model="deepseek/deepseek-chat",
    base_url=os.getenv("OPENAI_BASE_URL"),
    api_key=os.getenv("OPENAI_API_KEY"),
    temperature=0.1,
)

# ======================
# 工具层：结构化多文件读取
# ======================
@dataclass
class FileReadResult:
    """统一文件读取返回结构"""
    success: bool
    path: str
    content: Optional[str] = None
    error: Optional[str] = None
    meta: Optional[dict] = None

@tool("Read GitHub Files")
def read_github_files(repo_url: str, file_paths: List[str]) -> List[FileReadResult]:
    """
    批量读取 GitHub 仓库中的多个文件（支持路径校验与错误隔离）。
    
    参数示例：
    - repo_url: "https://github.com/psf/requests"
    - file_paths: ["src/requests/models.py", "src/requests/sessions.py", "src/requests/api.py"]
    """
    results = []
    repo_name = repo_url.replace("https://github.com/", "").strip()

    # 校验仓库可访问性
    try:
        repo = g.get_repo(repo_name)
    except Exception as e:
        return [FileReadResult(False, path, error=f"仓库访问失败: {str(e)}") for path in file_paths]

    # 逐个读取文件（错误不影响其他文件）
    for path in file_paths:
        try:
            content_obj = repo.get_contents(path)
            if isinstance(content_obj, list):
                results.append(FileReadResult(False, path, error="路径是目录，不是文件"))
                continue

            decoded_content = content_obj.decoded_content.decode("utf-8")
            results.append(FileReadResult(
                success=True,
                path=path,
                content=decoded_content[:4000],  # 限制长度，避免超上下文
                meta={"lines": len(decoded_content.splitlines())}
            ))
        except Exception as e:
            results.append(FileReadResult(False, path, error=f"读取失败: {str(e)}"))

    return results

# ======================
# Agent 层：强制无数据不分析
# ======================
code_architect = Agent(
    role="资深 Python 架构分析师",
    goal="基于真实源码进行严谨分析，拒绝猜测；能从多文件推导系统架构",
    backstory=(
        "你拥有 15 年 Python 后端开发经验，擅长通过代码还原模块职责、调用链与设计模式。"
        "你严格遵守规则：没有真实代码就绝不生成分析报告。"
    ),
    tools=[read_github_files],
    llm=llm,
    verbose=True,
    allow_delegation=False,
    max_iter=1,  # 仅允许 1 次工具调用（避免死循环）
)

# ======================
# Task 层：多文件架构分析（修正路径）
# ======================
architecture_analysis_task = Task(
    description=(
        "你将分析 Python 知名库 `requests` 的核心模块，步骤如下：\n"
        "1. 调用工具读取以下 3 个文件（路径已修正为仓库实际结构）：\n"
        "   - src/requests/models.py\n"
        "   - src/requests/sessions.py\n"
        "   - src/requests/api.py\n"
        "2. **关键约束**：若任意文件读取失败，立即停止并输出错误原因，禁止生成分析报告\n"
        "3. 基于真实代码完成分析：\n"
        "   - 各文件的核心职责（用表格呈现）\n"
        "   - 核心类/方法的调用关系（文字版流程图）\n"
        "   - 请求从发起到底层的完整生命周期\n"
        "   - 架构设计亮点与潜在改进点"
    ),
    expected_output=(
        "输出一份**架构级分析报告**，必须包含：\n"
        "1. 文件职责矩阵（表格）\n"
        "2. 核心类关系（文字流程图）\n"
        "3. 请求生命周期（步骤化描述）\n"
        "4. 设计评价（优点+改进建议）"
    ),
    agent=code_architect,
)

# ======================
# 流程控制：前置校验 + 执行
# ======================
def main():
    print("🚀 启动代码架构分析 Agent...")

    # 前置校验：测试仓库可访问性
    try:
        test_repo = g.get_repo("psf/requests")
        print(f"✅ 仓库验证成功：{test_repo.full_name}（默认分支：{test_repo.default_branch}）")
    except Exception as e:
        print(f"❌ 仓库访问失败：{e}")
        print("请检查：1. GITHUB_TOKEN 是否有效 2. 仓库名称是否正确")
        sys.exit(1)

    # 初始化 Crew
    crew = Crew(
        agents=[code_architect],
        tasks=[architecture_analysis_task],
        verbose=True,
        memory=False  # 禁用记忆（避免缓存旧错误）
    )

    # 执行任务（路径已修正）
    try:
        result = crew.kickoff(inputs={
            "repo_url": "https://github.com/psf/requests",
            "file_paths": ["src/requests/models.py", "src/requests/sessions.py", "src/requests/api.py"]
        })

        print("\n" + "="*60)
        print("✅ 分析完成！报告如下：")
        print("="*60)
        print(result.raw if hasattr(result, 'raw') else result)
        save_report(result, "requests")
    except Exception as e:
        print(f"❌ 执行中断：{e}")
        sys.exit(1)

if __name__ == "__main__":
    main()