from __future__ import annotations

import shutil
import subprocess
import tempfile
from pathlib import Path


CORPUS_DIR = Path(__file__).resolve().parent / "corpus"

CHROME_CANDIDATES = [
    r"C:\Program Files\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Google\Chrome\Application\chrome.exe",
    r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
]


def _find_browser() -> str:
    for path in CHROME_CANDIDATES:
        if Path(path).exists():
            return path
    for cmd in ("chrome", "msedge"):
        found = shutil.which(cmd)
        if found:
            return found
    raise FileNotFoundError("Chrome/Edge headless browser not found for PDF generation")


def _wrap_html(title: str, subtitle: str, body_html: str) -> str:
    return f"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="utf-8" />
<title>{title}</title>
<style>
  @page {{ size: A4; margin: 18mm 16mm; }}
  body {{
    font-family: "Microsoft YaHei", "PingFang SC", "Noto Sans SC", sans-serif;
    font-size: 11pt;
    line-height: 1.65;
    color: #1e293b;
  }}
  h1 {{ font-size: 18pt; color: #0f172a; margin-bottom: 4px; border-bottom: 2px solid #334155; padding-bottom: 8px; }}
  .meta {{ color: #64748b; font-size: 9.5pt; margin-bottom: 18px; }}
  h2 {{ font-size: 13.5pt; color: #1e3a8a; margin-top: 18px; margin-bottom: 8px; }}
  h3 {{ font-size: 11.5pt; color: #0f172a; margin-top: 12px; margin-bottom: 6px; }}
  table {{ width: 100%; border-collapse: collapse; margin: 12px 0; font-size: 9.8pt; }}
  th, td {{ border: 1px solid #cbd5e1; padding: 6px 8px; text-align: left; vertical-align: top; }}
  th {{ background-color: #f1f5f9; font-weight: 600; }}
  .page-break {{ page-break-before: always; }}
  ul, ol {{ margin: 6px 0 10px 18px; }}
  li {{ margin-bottom: 4px; }}
  code {{ font-family: Consolas, monospace; background: #f1f5f9; padding: 1px 4px; border-radius: 3px; font-size: 9.5pt; }}
</style>
</head>
<body>
<h1>{title}</h1>
<div class="meta">{subtitle}</div>
{body_html}
</body>
</html>
"""


RELEASE_POLICY_BODY = """
<h2>1. 发版窗口与封网红线</h2>
<p>为保障星云平台（NebulaCloud）线上服务稳定性，所有常规业务需求与基础设施变更必须严格遵守以下生产发版时间窗口：</p>
<ul>
  <li><strong>常规发版窗口</strong>：每周二、周四的 <code>14:00 - 18:00</code>，严禁在业务午高峰（11:30 - 13:30）与晚高峰（19:30 - 22:00）发起常规变更。</li>
  <li><strong>封网禁令</strong>：每周五 <code>16:00</code> 之后、法定节假日前 1 个工作日全天以及大促封网期间（618、双十一前后 3 天），一律禁止非紧急常规发版。</li>
  <li><strong>P0 紧急热修通道</strong>：遇到 P0 级线上故障或高危安全漏洞，可走「先止血发布、24 小时内补齐变更审批单与复盘记录」的应急绿色通道。</li>
</ul>

<h2>2. 生产发版三级签字审批链</h2>
<p>每次生产环境发版单（Release Ticket）必须在变更平台集齐以下<strong>三级签字审批</strong>，缺一不可，流水线才会自动解锁生产集群部署权限：</p>
<table>
  <thead>
    <tr><th>审批层级</th><th>审批角色</th><th>核心把关内容</th><th>超时升级规则</th></tr>
  </thead>
  <tbody>
    <tr><td>第一级审批</td><td>模块 Owner（代码评审人）</td><td>确认 Code Review 通过、单元测试与静态扫描 100% 绿灯、数据库 DDL 具备向后兼容性</td><td>4 小时未审批提醒备份 Owner</td></tr>
    <tr><td>第二级审批</td><td>QA 测试负责人</td><td>确认预发环境回归用例通过、核心接口压测指标达标、历史 Badcase 回归无退化</td><td>必须附测试报告链接方可签字</td></tr>
    <tr><td>第三级审批</td><td>业务负责人 / Tech Lead</td><td>核验变更影响面、灰度放量计划、回滚预案及值班人员就位情况</td><td>涉及 L0 核心交易需额外会签 SRE 负责人</td></tr>
  </tbody>
</table>

<div class="page-break"></div>
<h2>3. 灰度放量节奏与监控观察期</h2>
<p>生产部署严禁一次性全量覆盖（Big-Bang Release），统一遵循三阶段金丝雀灰度发布流程：</p>
<ol>
  <li><strong>第一阶段（5% 流量 / 1 个金丝雀 Pod）</strong>：观察至少 <strong>15 分钟</strong>，重点盯防应用错误日志、HTTP 5xx 曲线、JVM/Python 内存水位与数据库慢查。</li>
  <li><strong>第二阶段（25% 流量）</strong>：观察至少 <strong>15 分钟</strong>，核验核心业务转化指标、上游熔断器状态以及 P95 / P99 接口响应延迟。</li>
  <li><strong>第三阶段（100% 全量放量）</strong>：全量完成后继续留守观测 <strong>30 分钟</strong>，确认无异常方可在变更平台点击「发版验收关闭」。</li>
</ol>

<h2>4. 自动回滚红线与执行时效</h2>
<p>灰度或全量观察期间，只要触发下列任一红线指标，变更执行人必须无条件在 <strong>3 分钟内</strong> 通过 CI/CD 平台执行一键回滚，严禁在线上边观察边修 Bug：</p>
<ul>
  <li>核心接口 HTTP 5xx 错误率高于 <strong>0.5%</strong>（持续 2 分钟以上）；</li>
  <li>核心接口 P99 响应延迟较基线上升超过 <strong>30%</strong>；</li>
  <li>Pod 出现任意一次 <code>OOMKilled</code>（Exit Code 137）或连续 <code>CrashLoopBackOff</code>；</li>
  <li>资损、对账不平或权限越权告警触发。</li>
</ul>

<div class="page-break"></div>
<h2>5. 新人研发入职环境与首次上线规范</h2>
<p>新入职研发工程师（含校招应届生与实习生）需在入职前 2 周完成以下安全与工程准入培训：</p>
<ul>
  <li><strong>权限最小化原则</strong>：默认仅开通开发环境与测试环境写权限、预发环境只读日志权限；生产数据库只读查询权限需通过《数据安全分级与脱敏白皮书》考试后申请，且严禁申请生产库写权限。</li>
  <li><strong>首次上线结对制度</strong>：新人前 3 次生产发版必须由指定导师（Mentor）全程结对陪同执行灰度与监控盯盘。</li>
  <li><strong>密钥与代码红线</strong>：严禁将 <code>.env</code> 文件、数据库口令、第三方大模型 <code>API_KEY</code> 或私钥硬编码提交至任何 Git 仓库（含个人私有仓库），违规提交需在 30 分钟内完成密钥轮换并上报信息安全组。</li>
</ul>
"""


DATA_SECURITY_BODY = """
<h2>1. 四级数据安全分类标准</h2>
<p>依据国家数据安全法规与星云平台信息安全制度，平台全量数据资产按敏感程度划分为 L1 至 L4 四个等级，实施差异化加密、脱敏与审计管控：</p>
<table>
  <thead>
    <tr><th>安全等级</th><th>等级名称</th><th>典型数据样例</th><th>存储与传输要求</th></tr>
  </thead>
  <tbody>
    <tr><td><strong>L1</strong></td><td>公开数据</td><td>商品公开介绍、帮助中心文档、开源技术规范</td><td>明文存储，支持公网缓存分发</td></tr>
    <tr><td><strong>L2</strong></td><td>内部数据</td><td>内部系统监控指标、脱敏后的聚合统计报表、非敏感日志</td><td>内网鉴权访问，禁止公网匿名抓取</td></tr>
    <tr><td><strong>L3</strong></td><td>敏感数据</td><td>用户手机号、身份证号、电子邮箱、家庭住址、银行卡号</td><td>落盘 AES-256 加密，展示与日志强制脱敏</td></tr>
    <tr><td><strong>L4</strong></td><td>机密数据</td><td>支付私钥、数据库主账号密码、LLM API Key、用户密码哈希</td><td>托管于 KMS 密钥管理系统，严禁明文落盘或出现在日志/Prompt 中</td></tr>
  </tbody>
</table>

<div class="page-break"></div>
<h2>2. L3 敏感字段统一脱敏规则</h2>
<p>凡是在管理后台展示、应用日志打印、BI 导出或输入给大语言模型（LLM）之前，所有 L3 敏感字段必须经过统一脱敏 SDK 处理：</p>
<table>
  <thead>
    <tr><th>敏感字段类型</th><th>标准脱敏算法</th><th>脱敏后示例</th></tr>
  </thead>
  <tbody>
    <tr><td>中国大陆手机号</td><td>保留前 3 位与后 4 位，中间 4 位替换为星号</td><td><code>138****5678</code></td></tr>
    <tr><td>居民身份证号</td><td>保留前 6 位地区码与后 4 位校验码，中间 8 位脱敏</td><td><code>230102********1234</code></td></tr>
    <tr><td>电子邮箱地址</td><td>仅保留 @ 前首字符与末字符，中间统一替换为 <code>***</code></td><td><code>m***i@nebulacloud.cn</code></td></tr>
    <tr><td>银行卡号</td><td>保留前 4 位与后 4 位，中间按星号掩码</td><td><code>6222********8890</code></td></tr>
  </tbody>
</table>
<p><strong>AI 与大模型调用专项红线</strong>：严禁在未脱敏状态下将用户 L3/L4 原始数据直接拼接进外部第三方大模型 Prompt 或上传至外部在线知识库。RAG 知识库入库前必须经过正则与 NER 敏感实体扫描，自动拦截含明文 API Key 与身份证号的文档。</p>

<div class="page-break"></div>
<h2>3. 测试环境数据隔离与批量导出审批</h2>
<p>为杜绝生产隐私数据经由研发测试环境或离线表格外泄，所有团队必须严格落实以下管控条款：</p>
<ul>
  <li><strong>生产与测试物理隔离</strong>：严禁将生产数据库备份（Dump）直接还原到开发或测试环境。测试造数必须使用仿真脚本生成合成数据，或经由安全平台自动脱敏流水线清洗后同步。</li>
  <li><strong>批量导出审批门槛</strong>：后台单次导出含 L3 敏感字段的明细记录超过 <strong>1000 条</strong> 时，必须提交工单经<strong>部门总监 + 信息安全委员会联合审批</strong>；单次上限不得超过 50000 条。</li>
  <li><strong>水印与自动销毁</strong>：所有审批通过的离线导出文件（CSV / Excel / PDF）均强制嵌入下载人工号与时间戳隐形水印，文件存储于安全中转桶中并在 <strong>7 天</strong> 后自动销毁，严禁通过个人微信、QQ 或私人邮箱外发。</li>
</ul>
"""


def generate_pdf(html_str: str, output_pdf: Path) -> None:
    browser = _find_browser()
    CORPUS_DIR.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile("w", suffix=".html", encoding="utf-8", delete=False) as tmp:
        tmp.write(html_str)
        tmp_html = Path(tmp.name)
    try:
        cmd = [
            browser,
            "--headless=new",
            "--disable-gpu",
            "--no-sandbox",
            "--print-to-pdf-no-header",
            f"--print-to-pdf={output_pdf}",
            tmp_html.as_uri(),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if res.returncode != 0 or not output_pdf.exists():
            raise RuntimeError(f"Failed to generate PDF {output_pdf}: {res.stderr}")
        print(f"[OK] Generated PDF: {output_pdf.name} ({output_pdf.stat().st_size} bytes)")
    finally:
        tmp_html.unlink(missing_ok=True)


def main() -> None:
    generate_pdf(
        _wrap_html(
            "NebulaCloud 研发入职与生产发版审批规范",
            "文档编号：NC-ENG-REL-2026-V3 · 适用范围：全体研发 / QA / SRE · 密级：L2 内部",
            RELEASE_POLICY_BODY,
        ),
        CORPUS_DIR / "11_release_approval_policy.pdf",
    )
    generate_pdf(
        _wrap_html(
            "NebulaCloud 数据安全分级与脱敏白皮书",
            "文档编号：NC-SEC-DATA-2026-V2 · 发布部门：信息安全委员会 · 密级：L2 内部",
            DATA_SECURITY_BODY,
        ),
        CORPUS_DIR / "12_data_security_classification.pdf",
    )


if __name__ == "__main__":
    main()
