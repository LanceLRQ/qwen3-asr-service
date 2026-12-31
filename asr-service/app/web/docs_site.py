"""文档中心：服务端渲染仓库 Markdown 文档（GET /web-ui/docs）。

- 文档注册表为白名单：仅扫描仓库根 README*.md + docs/*.md + docs/api/*.md
  + docs/api/v2/*.md + docs/api/compat/*.md 和两个随包 Skill 指南，不递归（docs/plan/** 为
  内部资料，绝不暴露）；请求 slug 只在
  注册表内查找，不做任何文件系统路径拼接，天然防穿越。
- 标题锚点使用 GitHub 风格 slugify（中文标题可用），与文档内既有 #锚点 链接对齐。
- 文档间 .md 相对链接重写为 /web-ui/docs/<slug> 路由；指向仓库内其它文件的
  相对链接（如 config.example.yaml）重写为 GitHub blob 绝对链接。
"""

import html
from io import BytesIO
import logging
from pathlib import Path
import posixpath
import re
from zipfile import ZIP_DEFLATED, ZipFile

import markdown
from markdown.extensions import Extension
from markdown.treeprocessors import Treeprocessor

from app.web.page import load_page

logger = logging.getLogger(__name__)

GITHUB_BLOB_BASE = "https://github.com/LanceLRQ/qwen3-asr-service/blob/main"
GITHUB_RAW_BASE = "https://raw.githubusercontent.com/LanceLRQ/qwen3-asr-service/main"
DOCS_ROUTE_PREFIX = "/web-ui/docs"
# 文档内图片 docs/images/* 重写到此前缀（由网页宿主挂载 docs/images），离线可用
DOCS_MEDIA_PREFIX = "/web-ui/docs-media"
DOCS_MEDIA_RELROOT = "docs/images/"
SKILL_ROOT = Path("skills/qwen3-asr-service")
SKILL_GUIDES = {"skill": "references/usage.md", "skill_en": "references/usage_EN.md"}
SKILL_FILES = ("SKILL.md", "scripts/asr.py", *SKILL_GUIDES.values())

# 侧边导航顺序与短标题（slug 去 _en 后缀为键；不在表中的文档排在末尾、用文件名兜底）
# api/v2/* 为 API v2 概览下的子文档，导航中缩进显示（见 _build_nav 的 sub 类）
_NAV_ORDER = [
    "readme", "skill", "webui", "deployment", "configuration", "troubleshooting", "development",
    "api/v2", "api/v2/basics", "api/v2/transcription", "api/v2/tasks", "api/v2/speakers",
    "api/v1", "api/compat", "api/compat/openai", "api/compat/dashscope", "architecture",
]
_NAV_TITLES = {
    "readme": ("项目主页", "Home"),
    "skill": ("Agent 日常使用", "Using the agent skill"),
    "webui": ("WebUI 使用指南", "WebUI guide"),
    "deployment": ("部署指南", "Deployment"),
    "configuration": ("配置文档", "Configuration"),
    "troubleshooting": ("调优与排错", "Tuning & Troubleshooting"),
    "development": ("开发指南", "Development"),
    "api/v2": ("API v2（默认）", "API v2 (default)"),
    "api/v2/basics": ("基础接口", "Basics"),
    "api/v2/transcription": ("转写", "Transcription"),
    "api/v2/tasks": ("任务管理", "Task Management"),
    "api/v2/speakers": ("说话人管理", "Speaker Management"),
    "api/v1": ("API v1（兼容）", "API v1 (legacy)"),
    "api/compat": ("兼容接口", "Compatibility"),
    "api/compat/openai": ("OpenAI 兼容", "OpenAI"),
    "api/compat/dashscope": ("DashScope 兼容", "DashScope"),
    "architecture": ("架构说明", "Architecture"),
    "vllm-vs-standard": ("vLLM 引擎特性总览", "vLLM Engine Feature Overview"),
}


def _github_slugify(value: str, separator: str) -> str:
    """GitHub 风格标题锚点：小写、去标点（保留 unicode 字母数字/下划线/连字符）、空格转连字符。"""
    value = value.strip().lower()
    value = re.sub(r"[^\w\- ]", "", value, flags=re.UNICODE)
    return value.replace(" ", separator)


def _slug_for(relpath: str) -> str:
    """README.md → readme；docs/x.md → x；docs/api/x.md → api/x（统一小写）。"""
    if relpath.startswith("README"):
        return relpath[: -len(".md")].lower()
    return relpath[len("docs/"): -len(".md")].lower()


def _slug_lang(slug: str) -> tuple[bool, str, str]:
    """返回 (is_en, base, alt_slug)。
    README 语言极性与其余文档相反：英文为 README.md(readme)、中文为 README_zh.md(readme_zh)；
    其余文档：中文为基名、英文为 *_en。"""
    if slug == "readme":
        return True, "readme", "readme_zh"
    if slug == "readme_zh":
        return False, "readme", "readme"
    is_en = slug.endswith("_en")
    base = slug[: -len("_en")] if is_en else slug
    return is_en, base, (base if is_en else f"{slug}_en")


def _scan_registry(repo_root: Path) -> dict:
    """只注册白名单目录中的公开文档，不跟随指向其它目录的符号链接。"""
    candidates = [repo_root / "README.md", repo_root / "README_zh.md"]
    for sub in ("docs", "docs/api", "docs/api/v2", "docs/api/compat"):
        directory = repo_root / sub
        if directory.is_dir() and directory.resolve() == directory:
            candidates.extend(sorted(directory.glob("*.md")))
    registry = {}
    for path in candidates:
        if not path.is_file() or path.is_symlink():
            continue
        rel = path.relative_to(repo_root).as_posix()
        registry[_slug_for(rel)] = {
            "relpath": rel,
            "title": path.stem,
        }
    for slug, name in SKILL_GUIDES.items():
        path = repo_root / SKILL_ROOT / name
        if path.is_file() and path.resolve() == path:
            registry[slug] = {"relpath": path.relative_to(repo_root).as_posix(), "title": path.stem}
    if not registry:
        logger.warning("文档中心未发现任何文档（扫描根：%s），/web-ui/docs 将返回 404", repo_root)
    return registry


class _LinkRewriter(Treeprocessor):
    """重写 <a href>：.md 相对链接 → 文档路由；其它仓库内相对链接 → GitHub blob。"""

    def __init__(self, md, cur_dir: str, rel_to_slug: dict):
        super().__init__(md)
        self._cur_dir = cur_dir  # 当前文档相对仓库根的目录（"" / "docs" / "docs/api"）
        self._rel_to_slug = rel_to_slug

    def run(self, root):
        for a in root.iter("a"):
            href = a.get("href")
            if href:
                a.set("href", self._rewrite(href))
        for img in root.iter("img"):
            src = img.get("src")
            if src:
                img.set("src", self._rewrite_img(src))

    def _rewrite_img(self, src: str) -> str:
        """重写 <img src>：仓库内 docs/images/* → 本地静态路由（离线可用）；其它仓库内
        相对图片回退 GitHub raw（blob 不内联图片）；外链 / data: 原样保留。"""
        if src.startswith(("http://", "https://", "data:", "#")):
            return src
        path = src.partition("#")[0].partition("?")[0]
        norm = posixpath.normpath(posixpath.join(self._cur_dir, path))
        if norm.startswith(DOCS_MEDIA_RELROOT):
            return f"{DOCS_MEDIA_PREFIX}/{norm[len(DOCS_MEDIA_RELROOT):]}"
        if norm.startswith(".."):  # 越出仓库根，无法定位，原样保留
            return src
        return f"{GITHUB_RAW_BASE}/{norm}"

    def _rewrite(self, href: str) -> str:
        if href.startswith(("http://", "https://", "#", "mailto:")):
            return href
        path, _, anchor = href.partition("#")
        suffix = f"#{anchor}" if anchor else ""
        path = path.partition("?")[0]  # 剥离查询字符串，避免 slug 匹配失败
        norm = posixpath.normpath(posixpath.join(self._cur_dir, path))
        slug = self._rel_to_slug.get(norm)
        if slug is not None:
            return f"{DOCS_ROUTE_PREFIX}/{slug}{suffix}"
        if norm.startswith(".."):  # 越出仓库根，无法定位，原样保留
            return href
        return f"{GITHUB_BLOB_BASE}/{norm}{suffix}"


class _LinkRewriteExtension(Extension):
    def __init__(self, cur_dir: str, rel_to_slug: dict):
        super().__init__()
        self._cur_dir = cur_dir
        self._rel_to_slug = rel_to_slug

    def extendMarkdown(self, md):
        md.treeprocessors.register(
            _LinkRewriter(md, self._cur_dir, self._rel_to_slug), "docs_link_rewrite", 5
        )


def _build_nav(active_slug: str, registry: dict) -> str:
    """生成与当前文档同语言的侧边导航（文档头部自带中英切换链接）。"""
    is_en = _slug_lang(active_slug)[0]

    def sort_key(slug: str):
        base = _slug_lang(slug)[1]
        try:
            return (_NAV_ORDER.index(base), slug)
        except ValueError:
            return (len(_NAV_ORDER), slug)

    items = []
    for slug in sorted(registry, key=sort_key):
        s_en, base, _ = _slug_lang(slug)
        if s_en != is_en:
            continue
        titles = _NAV_TITLES.get(base)
        label = titles[1 if is_en else 0] if titles else registry[slug]["title"]
        classes = []
        if base.startswith(("api/v2/", "api/compat/")):   # 子文档：导航缩进
            classes.append("sub")
        if slug == active_slug:
            classes.append("active")
        cls = f' class="{" ".join(classes)}"' if classes else ""
        items.append(
            f'<a href="{DOCS_ROUTE_PREFIX}/{slug}"{cls}>{html.escape(label)}</a>'
        )
    return "\n      ".join(items)


class DocsSite:
    """首次访问帮助时创建，注册表和页面缓存仅属于本次挂载。"""

    def __init__(self, repo_root: Path):
        self.repo_root = repo_root
        self.registry = _scan_registry(repo_root)
        self._page_cache: dict[str, str] = {}

    def skill_files(self) -> list[Path]:
        paths = [self.repo_root / SKILL_ROOT / name for name in SKILL_FILES]
        return paths if all(p.is_file() and p.resolve() == p for p in paths) else []

    def skill_package(self) -> bytes | None:
        """仅打包固定的公开文件，绝不递归收集本地录音、任务清单或配置。"""
        paths = self.skill_files()
        if not paths:
            return None
        output = BytesIO()
        with ZipFile(output, "w", ZIP_DEFLATED) as archive:
            for path in paths:
                archive.write(path, path.relative_to(self.repo_root / "skills"))
        return output.getvalue()

    def render_doc_page(self, slug: str) -> str | None:
        """渲染整页 HTML；slug 不在注册表或文档不可读时返回 None（路由层转 404）。"""
        registry = self.registry
        info = registry.get(slug)
        if info is None:
            return None
        cached = self._page_cache.get(slug)
        if cached is not None:
            return cached

        path = self.repo_root / info["relpath"]
        try:
            text = path.read_text(encoding="utf-8")
        except OSError as e:
            logger.warning(f"文档读取失败 {info['relpath']}: {e}")
            return None

        template = load_page("docs_template")
        title = next((line[2:].strip() for line in text.splitlines() if line.startswith("# ")), path.name)

        rel_to_slug = {v["relpath"]: k for k, v in registry.items()}
        is_readme = slug in ("readme", "readme_zh")
        md = markdown.Markdown(
            extensions=[
                "tables",
                "fenced_code",
                "toc",
                *(["md_in_html"] if is_readme else []),
                _LinkRewriteExtension(posixpath.dirname(info["relpath"]), rel_to_slug),
            ],
            extension_configs={"toc": {"slugify": _github_slugify}},
        )
        # 中英对侧 slug（仅当对侧存在时注入）：供前端语言切换/首访自动跳版本
        is_en, _, alt = _slug_lang(slug)
        skill = ""
        if is_readme:
            source = self.repo_root / SKILL_ROOT / "SKILL.md"
            try:
                if source.is_file() and source.resolve() == source:
                    skill = source.read_text(encoding="utf-8")
            except (OSError, UnicodeError):
                logger.warning("无法读取随包 Skill，保留在线地址")
        page = (
            template
            .replace("__DOC_TITLE__", html.escape(title))
            .replace("__DOC_NAV__", _build_nav(slug, registry))
            .replace("__DOC_LANG__", "en" if is_en else "zh")
            .replace("__DOC_ALT_SLUG__", alt if alt in registry else "")
            .replace("__DOC_BODY__", md.convert(text))
            .replace("__SKILL_PACKAGE__", "1" if skill and self.skill_files() else "0")
            .replace("__DOC_SKILL__", html.escape(skill))
        )
        self._page_cache[slug] = page
        return page
