"""半导体行业年报 RAG 项目的全局配置。"""
from pathlib import Path

ROOT = Path(__file__).resolve().parent
DATA_DIR = ROOT / "data"
PDF_DIR = DATA_DIR / "pdf"
EXTRACTED_DIR = DATA_DIR / "extracted"
INDEX_DIR = DATA_DIR / "index"
EVAL_DIR = ROOT / "eval"

# 所选公司覆盖半导体产业链：晶圆代工、设备、设计、封测、材料。
# report_year 表示要下载的年报年份（2025 年年报于 2026 年 3-5 月披露）。
COMPANIES = [
    {"code": "688981", "name": "中芯国际", "short": "中芯国际", "segment": "晶圆代工"},
    {"code": "688347", "name": "华虹公司", "short": "华虹公司", "segment": "晶圆代工"},
    {"code": "002371", "name": "北方华创", "short": "北方华创", "segment": "半导体设备"},
    {"code": "688012", "name": "中微公司", "short": "中微公司", "segment": "半导体设备"},
    {"code": "688072", "name": "拓荆科技", "short": "拓荆科技", "segment": "半导体设备"},
    {"code": "603501", "name": "韦尔股份", "short": "韦尔股份", "segment": "芯片设计-CIS"},
    {"code": "603986", "name": "兆易创新", "short": "兆易创新", "segment": "芯片设计-存储/MCU"},
    {"code": "688008", "name": "澜起科技", "short": "澜起科技", "segment": "芯片设计-接口"},
    {"code": "002049", "name": "紫光国微", "short": "紫光国微", "segment": "芯片设计-安全/FPGA"},
    {"code": "600584", "name": "长电科技", "short": "长电科技", "segment": "封装测试"},
    {"code": "688126", "name": "沪硅产业", "short": "沪硅产业", "segment": "半导体材料-硅片"},
    {"code": "300661", "name": "圣邦股份", "short": "圣邦股份", "segment": "芯片设计-模拟"},
]

REPORT_YEAR = 2025
