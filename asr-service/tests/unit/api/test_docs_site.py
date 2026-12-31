"""文档中心测试（app/web/docs_site.py + /web-ui/docs 路由）。

- 假仓库（tmp_path）验证：注册表白名单、链接重写、锚点 slugify、404、容错。
- 真实仓库验证：docs/plan 绝不进入注册表。
"""
from html import escape
from io import BytesIO
from zipfile import ZipFile
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from app.web.docs_site import DocsSite
from app.web.mount import mount_web


@pytest.fixture
def fake_repo(tmp_path):
    """构造独立的最小仓库布局。"""
    (tmp_path / "docs" / "api" / "v2").mkdir(parents=True)
    (tmp_path / "docs" / "plan").mkdir()
    (tmp_path / "README.md").write_text(
        "# Home\n\n![Preview](docs/images/offline.webp)\n\n[Deployment](docs/deployment.md)\n",
        encoding="utf-8",
    )
    (tmp_path / "README_zh.md").write_text("# 项目主页\n", encoding="utf-8")
    (tmp_path / "docs" / "api" / "v2" / "basics.md").write_text(
        "# 基础接口\n\n[概览](../v2.md)\n", encoding="utf-8"
    )
    (tmp_path / "docs" / "api" / "v2" / "basics_EN.md").write_text(
        "# Basics\n\n[overview](../v2_EN.md)\n", encoding="utf-8"
    )
    (tmp_path / "docs" / "deployment.md").write_text(
        "# 部署指南\n\n## 启动参数（完整表）\n\n"
        "[API v2](api/v2.md#响应格式) | [回主页](../README.md)\n"
        "[示例配置](../asr-service/config.example.yaml)\n"
        "[官网](https://example.com/x.md)\n",
        encoding="utf-8",
    )
    (tmp_path / "docs" / "api" / "v2.md").write_text(
        "# API v2\n\n## 响应格式\n\n[配置](../configuration.md)\n", encoding="utf-8"
    )
    (tmp_path / "docs" / "plan" / "secret.md").write_text("# 内部资料\n", encoding="utf-8")
    return tmp_path


@pytest.fixture
def site(fake_repo):
    return DocsSite(fake_repo)


def _client(root):
    app = FastAPI()
    mount_web(app, root)
    return TestClient(app)


# ---------- 注册表（白名单） ----------

def test_registry_scans_whitelist_only(site):
    reg = site.registry
    assert set(reg) == {
        "readme", "readme_zh", "deployment",
        "api/v2", "api/v2/basics", "api/v2/basics_en",
    }


def test_registry_scans_v2_subfolder(site):
    # docs/api/v2/** 子文档纳入注册表，slug 保留多级路径
    reg = site.registry
    assert reg["api/v2/basics"]["relpath"] == "docs/api/v2/basics.md"


def test_registry_excludes_plan(site):
    assert not any("plan" in s for s in site.registry)


def test_real_repo_registry_never_exposes_plan():
    # 真实仓库根：docs/plan/** 大量内部资料必须不可达
    reg = DocsSite(Path(__file__).resolve().parents[4]).registry
    assert reg, "真实仓库应能扫描到文档"
    assert "api/v2/basics" in reg and "api/compat/openai" in reg
    assert not any("plan" in info["relpath"] for info in reg.values())


# ---------- 渲染与链接重写 ----------

def test_render_rewrites_md_links_to_routes(site):
    page = site.render_doc_page("deployment")
    assert 'href="/web-ui/docs/api/v2#响应格式"' in page      # 带锚点的 .md 链接
    assert 'href="/web-ui/docs/readme"' in page               # ../README.md 归一化
    assert (
        'href="https://github.com/LanceLRQ/qwen3-asr-service/blob/main/'
        'asr-service/config.example.yaml"' in page
    )                                                          # 仓库内非文档文件 → GitHub
    assert 'href="https://example.com/x.md"' in page          # 外链原样保留


def test_render_github_style_anchor_for_chinese_heading(site):
    page = site.render_doc_page("deployment")
    # GitHub 规则：小写、去标点（含中文括号）、空格转连字符
    assert 'id="启动参数完整表"' in page


def test_render_subdir_doc_resolves_parent_links(site):
    page = site.render_doc_page("api/v2")
    # docs/api/v2.md 里的 ../configuration.md 不在注册表 → GitHub 兜底
    assert "blob/main/docs/configuration.md" in page


def test_render_rewrites_img_to_local_media(site):
    # docs/images/* 图片重写为本地静态路由（不再依赖 GitHub raw 链接）
    page = site.render_doc_page("readme")
    assert 'src="/web-ui/docs-media/offline.webp"' in page
    assert "raw.githubusercontent.com" not in page


def test_render_v2_subdoc_rewrites_overview_link(site):
    # docs/api/v2/basics.md 里的 ../v2.md 命中注册表 → 文档路由
    page = site.render_doc_page("api/v2/basics")
    assert 'href="/web-ui/docs/api/v2"' in page


def test_nav_marks_v2_subdoc_with_sub_class(site):
    page = site.render_doc_page("api/v2/basics")
    nav = _doc_nav(page)
    assert 'href="/web-ui/docs/api/v2/basics" class="sub active"' in nav   # 子文档缩进 + 高亮
    assert '<a href="/web-ui/docs/api/v2">' in nav                         # 概览页同组、无 sub/active 类


def test_render_caches_page(site):
    p1 = site.render_doc_page("readme")
    p2 = site.render_doc_page("readme")
    assert p1 is p2


# ---------- 路由 ----------

def test_render_injects_lang_and_alt_slug(site):
    """i18n 联动注入：__DOC_LANG__/__DOC_ALT_SLUG__ 按 slug 与对侧版本存在性替换。"""
    page = site.render_doc_page("readme")
    assert 'data-doc-lang="en"' in page and 'data-doc-alt="readme_zh"' in page
    page_zh = site.render_doc_page("readme_zh")
    assert 'data-doc-lang="zh"' in page_zh and 'data-doc-alt="readme"' in page_zh
    # 无英文镜像的文档：ALT 注入空串（前端仅切界面文案，不跳转）
    page_dep = site.render_doc_page("deployment")
    assert 'data-doc-lang="zh"' in page_dep and 'data-doc-alt=""' in page_dep
    # 占位符不残留
    assert "__DOC_LANG__" not in page and "__DOC_ALT_SLUG__" not in page


def test_docs_index_renders_readme(fake_repo):
    resp = _client(fake_repo).get("/web-ui/docs")
    assert resp.status_code == 200
    assert "Home" in resp.text
    assert 'href="/web-ui/docs/deployment"' in resp.text


def test_skill_is_bundled_as_text_only_on_home(fake_repo):
    path = fake_repo / "skills/qwen3-asr-service/SKILL.md"
    path.parent.mkdir(parents=True)
    text = "---\nname: example\n---\n</template><b>{{ value }}</b> & <key>\n"
    path.write_text(text, encoding="utf-8")
    client = _client(fake_repo)
    for route in ("", "/readme", "/readme_zh"):
        page = client.get("/web-ui/docs" + route).text
        assert f'<template id="project-skill">{escape(text)}</template>' in page
    assert escape(text) not in client.get("/web-ui/docs/deployment").text
    assert client.get("/web-ui/docs/skills/qwen3-asr-service/SKILL.md").status_code == 404


def test_skill_package_only_includes_approved_files(fake_repo):
    base = fake_repo / "skills/qwen3-asr-service"
    files = ("SKILL.md", "scripts/asr.py", "references/usage.md", "references/usage_EN.md")
    for name in (*files, ".env", "scripts/private.py", "references/notes.md", "asr-output/manifest.json"):
        path = base / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(name, encoding="utf-8")
    client = _client(fake_repo)
    assert 'data-skill-package="1"' in client.get("/web-ui/docs").text
    assert client.get("/web-ui/docs/skill").status_code == 200
    assert client.get("/web-ui/docs/skill_en").status_code == 200
    assert client.get("/web-ui/docs/notes").status_code == 404
    response = client.get("/web-ui/skill.zip")
    assert response.headers["content-type"] == "application/zip"
    assert "attachment" in response.headers["content-disposition"]
    with ZipFile(BytesIO(response.content)) as archive:
        assert sorted(archive.namelist()) == sorted("qwen3-asr-service/" + name for name in files)
        for name in files:
            assert archive.read("qwen3-asr-service/" + name) == name.encode()


def test_skill_package_requires_all_files_and_rejects_symlinks(fake_repo):
    base = fake_repo / "skills/qwen3-asr-service"
    base.mkdir(parents=True)
    (base / "SKILL.md").write_text("offline", encoding="utf-8")
    client = _client(fake_repo)
    assert 'data-skill-package="0"' in client.get("/web-ui/docs").text
    assert client.get("/web-ui/skill.zip").status_code == 404
    (base / "references").mkdir()
    for lang in ("", "_EN"):
        (base / f"references/usage{lang}.md").write_text("guide", encoding="utf-8")
    (base / "scripts").mkdir()
    try:
        (base / "scripts/asr.py").symlink_to(fake_repo / "docs/plan/secret.md")
    except OSError:
        pytest.skip("当前环境不支持创建符号链接")
    assert _client(fake_repo).get("/web-ui/skill.zip").status_code == 404


def test_skill_missing_or_symlink_does_not_expose_other_files(fake_repo):
    empty = '<template id="project-skill"></template>'
    assert empty in DocsSite(fake_repo).render_doc_page("readme")
    try:
        (fake_repo / "skills").symlink_to(fake_repo / "docs/plan", target_is_directory=True)
    except OSError:
        pytest.skip("当前环境不支持创建符号链接")
    secret = fake_repo / "docs/plan/qwen3-asr-service/SKILL.md"
    secret.parent.mkdir()
    secret.write_text("private skill", encoding="utf-8")
    page = DocsSite(fake_repo).render_doc_page("readme_zh")
    assert empty in page and "private skill" not in page


@pytest.mark.parametrize("slug, other, anchor", [
    ("readme", "readme_zh", "quick-start"),
    ("readme_zh", "readme", "快速开始"),
])
def test_readme_intro_keeps_markdown_and_local_links(slug, other, anchor):
    page = DocsSite(Path(__file__).resolve().parents[4]).render_doc_page(slug)
    intro, body = page.split('<div align="center">', 1)[1].split("</div>", 1)
    assert "<h1 " in intro and "Qwen3-ASR Service</h1>" in intro
    assert intro.count("<img ") == 7
    assert f'href="/web-ui/docs/{other}"' in intro
    assert f'href="#{anchor}"' in intro and f'id="{anchor}"' in body
    assert "start" in body and ".webp" in body


def test_repository_readmes_offer_the_same_skill_url_and_prompt():
    site = DocsSite(Path(__file__).resolve().parents[4])
    url = "https://raw.githubusercontent.com/LanceLRQ/qwen3-asr-service/main/skills/qwen3-asr-service/SKILL.md"
    for slug in ("readme", "readme_zh"):
        page = site.render_doc_page(slug)
        blocks = [part.split("</code>")[0].strip() for part in page.split('<code class="language-text">')[1:]]
        assert url in blocks
        assert any(url in block and "review.wav" in block for block in blocks)
        assert "name: qwen3-asr-service" in page


def test_docs_page_ok_and_nav_marks_active(fake_repo):
    resp = _client(fake_repo).get("/web-ui/docs/deployment")
    assert resp.status_code == 200
    assert 'class="active"' in resp.text


def test_docs_unknown_slug_404(fake_repo):
    assert _client(fake_repo).get("/web-ui/docs/nonexistent").status_code == 404


def test_docs_plan_slug_404(fake_repo):
    assert _client(fake_repo).get("/web-ui/docs/plan/secret").status_code == 404


def test_docs_traversal_404(fake_repo):
    c = _client(fake_repo)
    assert c.get("/web-ui/docs/../README").status_code in (404, 400)
    assert c.get("/web-ui/docs/..%2F..%2Fetc%2Fpasswd").status_code in (404, 400)


def test_docs_missing_root_404(tmp_path):
    assert _client(tmp_path / "nowhere").get("/web-ui/docs").status_code == 404


def test_docs_roots_and_media_are_isolated(fake_repo):
    media = fake_repo / "docs" / "images"
    media.mkdir()
    (media / "offline.webp").write_bytes(b"preview")
    other = fake_repo / "other"
    other.mkdir()
    (other / "README.md").write_text("# Other host", encoding="utf-8")
    one, two = _client(fake_repo), _client(other)
    assert "Home" in one.get("/web-ui/docs").text
    assert "Other host" in two.get("/web-ui/docs").text
    assert "Other host" not in one.get("/web-ui/docs").text
    assert one.get("/web-ui/docs-media/offline.webp").content == b"preview"
    assert two.get("/web-ui/docs-media/offline.webp").status_code == 404
    assert one.get("/web-ui/docs-media/..%2Fplan%2Fsecret.md").status_code == 404


def test_docs_symlink_to_plan_not_public(fake_repo):
    docs = fake_repo / "docs"
    try:
        (docs / "alias.md").symlink_to(docs / "plan" / "secret.md")
        (docs / "images").symlink_to(docs / "plan", target_is_directory=True)
    except OSError:
        pytest.skip("当前环境不支持创建符号链接")
    client = _client(fake_repo)
    assert client.get("/web-ui/docs/alias").status_code == 404
    assert client.get("/web-ui/docs-media/secret.md").status_code == 404


# ---------- 导航语言分组 ----------

def _doc_nav(page: str) -> str:
    """提取文档侧边导航（页面首个 nav 是应用栏，需定位 docs-sidebar）。"""
    return page.split('class="docs-sidebar"')[1].split("</nav>")[0]


def test_nav_groups_by_language(site):
    en = site.render_doc_page("readme")
    assert "/web-ui/docs/readme_zh" not in _doc_nav(en)   # 英文导航不混中文文档
    zh = site.render_doc_page("readme_zh")
    assert "/web-ui/docs/readme_zh" in _doc_nav(zh)


# ---------- Studio Console 外壳 ----------

def test_docs_page_uses_console_shell(site):
    """文档页接入新版 UI 框架：vendor 脚本 + 共享样式 + v-pre 保护服务端 HTML。"""
    page = site.render_doc_page("readme")
    from app.web.page import ASSET_PREFIX
    for asset in ("vendor/vue-3.5.35.global.prod.js", "vendor/naive-ui-2.44.1.prod.js", "app.css", "docs.js"):
        assert f"{ASSET_PREFIX}/{asset}" in page
    assert 'class="markdown-body" v-pre' in page   # 正文跳过 Vue 编译（防 {{ }} 示例被误解析）
    assert 'class="appbar"' in page
