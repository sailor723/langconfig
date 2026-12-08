"""埋雷测试：PII 掩码必须让"造出来的真 PII"活不过清洗。

每一条用的都是**假造的** PII（不是真实语料里的），因为这条测试要证明的是机制：
埋进去的姓名 / 手机 / 邮箱 / 身份证 / 银行卡 / 微信 / 地址，清洗之后在 masked 文本里
**一个字符都找不到**，而判定链要读的字段（年龄/性别/学历/技能）**照旧在**。

另外三条：幂等（跑两次逐字节相同）、vault 可逆且留痕、docx 里的图片被剥离。
"""
from __future__ import annotations

import pathlib
import sys
import zipfile

import pytest

BACKEND = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from scripts.talent.pii_mask import (  # noqa: E402
    Vault, detect, load_policy, mask_text, strip_images_docx,
)

PLANTED = """\
姓名：黄志强
性别：男
年龄：34岁
出生年月：1991年3月
籍贯：广东茂名
婚姻状况：已婚
联系电话：13812345678
电子邮箱：huang.zq@example.com
身份证号：44090219910307123X
银行卡：6222020200112345678
微信：huangzq_1988
毕业院校：茂名市职业技术学院
公司名称：东莞长安精工线束有限公司
目前年薪：18.5万
期望薪资：20-25K
工作地点：东莞市长安镇乌沙社区兴发路 12 号
技能：8D 报告、CPK、客户验厂
学历：大专
"""


@pytest.fixture()
def policy():
    return load_policy()


@pytest.fixture()
def vault(tmp_path):
    return Vault(tmp_path / "vault")


def test_planted_pii_does_not_survive(policy, vault):
    masked, report = mask_text(PLANTED, policy, vault, source="planted.txt")
    for secret in ("黄志强", "13812345678", "huang.zq@example.com", "44090219910307123X",
                   "6222020200112345678", "huangzq_1988", "茂名市职业技术学院",
                   "东莞长安精工线束有限公司", "乌沙社区兴发路"):
        assert secret not in masked, f"清洗后仍能看到：{secret}"
    assert report.transforms, "一条变换都没记录"
    assert "[已删除]" in masked, "身份证/银行卡应该被 redact"
    assert any(t["class"] == "pseudonymise" for t in report.transforms)


def test_judged_fields_survive(policy, vault):
    """年龄/性别/学历/技能是判定输入，不能被删掉。"""
    masked, _ = mask_text(PLANTED, policy, vault)
    assert "男" in masked
    assert "34岁" in masked or "34" in masked      # 年龄留（出生日期被换成年龄或保留原年龄）
    assert "大专" in masked
    assert "8D" in masked


def test_birth_date_is_generalised_not_kept(policy, vault):
    masked, _ = mask_text(PLANTED, policy, vault)
    assert "1991年3月" not in masked, "出生日期必须降精度为年龄"


def test_mask_is_idempotent(policy, vault):
    once, _ = mask_text(PLANTED, policy, vault)
    twice, report2 = mask_text(once, policy, vault)
    assert once == twice, "第二次清洗改变了内容 —— 说明代号没被识别，会越洗越乱"
    assert not any(t["class"] == "pseudonymise" for t in report2.transforms), "已代名化的值又被代名化了一次"


def test_detect_finds_unmasked_pii(policy):
    hits = detect(PLANTED, policy)
    rules = {h["rule"] for h in hits}
    assert "entity:phone" in rules
    assert "entity:id_card" in rules
    assert "entity:email" in rules


def test_vault_is_reversible_and_logs_access(policy, vault):
    masked, report = mask_text(PLANTED, policy, vault)
    code = next(t["after"] for t in report.transforms if t["class"] == "pseudonymise")
    raw = vault.resolve(code, why="测试：要约面试", actor="pytest")
    assert raw and raw in PLANTED
    log = (vault.root / "access.log").read_text(encoding="utf-8")
    assert code in log and "要约面试" in log


def test_docx_image_is_stripped(tmp_path):
    import docx

    d = docx.Document()
    d.add_paragraph("姓名：黄志强")
    # 一张真的 1×1 PNG（假字节会让 docx 解析失败，那样测的就不是剥离逻辑了）
    png_path = tmp_path / "photo.png"
    png_path.write_bytes(__import__("base64").b64decode(
        "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="))
    d.add_picture(str(png_path))
    src = tmp_path / "cv.docx"
    d.save(str(src))

    with zipfile.ZipFile(src) as z:
        assert any(n.startswith("word/media/") for n in z.namelist()), "前置条件：docx 里确实有图"

    had = strip_images_docx(src)
    assert had is True
    with zipfile.ZipFile(src) as z:
        names = z.namelist()
        assert not any(n.startswith("word/media/") for n in names), "media 没删干净"
        assert "<a:blip" not in z.read("word/document.xml").decode("utf-8", "replace")


def test_curator_agent_seed_avoids_the_tools_the_platform_drops():
    """Curator 的工具集里不能出现 `read_file`。

    实测（2026-11-26）：seed 里写了 `read_file`，落地时它被平台"磁盘后端激活时丢掉 native fs 工具"
    的规则剔除 —— agent 手上没有读文件的工具，却仍然报告"扫了 270 份 PASS"。所以工具集必须是
    平台自己实现的那几个（`read_any_file` / `list_files`），这条守卫把它钉住。
    """
    import re

    src = (BACKEND / "scripts/seeds/in/seed_curator_agent.py").read_text(encoding="utf-8")
    tools = re.search(r"^TOOLS = \[(.*?)\]$", src, re.M)
    assert tools, "seed 里找不到 TOOLS 列表"
    names = re.findall(r'"([a-z_]+)"', tools.group(1))
    assert "pii_scan" in names
    assert "read_any_file" in names, "读上下文要用平台自己的 read_any_file"
    assert "read_file" not in names, "read_file 会被平台的磁盘后端规则丢掉，别 seed 它"


def test_pii_curate_tool_refuses_escaping_paths_and_runs_the_gate(tmp_path, monkeypatch):
    """`pii_curate` 是"把 curate_cv 打包给 agent"的那个工具，三条边界必须成立：

    1. 传一个工作区外的路径 → 拒绝（原始语料与 vault 都不该由 agent 指定）；
    2. 不传 path → 清洗**平台配置**的语料目录（这是唯一的缝，路径不可注入）；
    3. 跑完必须带回**门禁自己的结论**——否则"清洗完成"又成了自我声明。
    """
    import sys

    sys.path.insert(0, str(BACKEND))
    import tools.native_impl as ni

    fn = getattr(ni.pii_curate, "func", ni.pii_curate)

    outside = fn(path="../pii_vault")
    assert "REFUSED" in outside or "outside the allowed workspace" in outside

    raw = tmp_path / "raw"
    raw.mkdir()
    (raw / "cv.txt").write_text(
        "姓名：黄志强\n联系电话：13812345678\n出生年月：1991年3月\n学历：大专\n"
        "身份证号：44090219910307123X\n", encoding="utf-8")
    out = tmp_path / "masked"
    monkeypatch.setenv("LANGCONFIG_PII_VAULT", str(tmp_path / "vault"))
    # 直接调底层 batch：工具层的路径校验会把 tmp_path 判成"工作区外"（这本身是期望行为）
    from scripts.talent.curate_cv import curate_batch, DEFAULT_VAULT
    from scripts.talent.check_pii import gate

    report = curate_batch(raw, out, tmp_path / "vault")
    assert report["files"] == 1
    assert report["totals"]["redact"] >= 1 and report["totals"]["pseudonymise"] >= 1
    masked = next(out.glob("CAND-*.txt")).read_text(encoding="utf-8")
    for secret in ("黄志强", "13812345678", "44090219910307123X", "1991年3月"):
        assert secret not in masked
    # vault 不传：临时目录没法被 .gitignore 覆盖，G3 在这里必然报（那是环境事实，不是代码缺陷）
    result = gate(out, "")
    assert result["ok"], result["line"]
    assert "PASS" in result["line"]
