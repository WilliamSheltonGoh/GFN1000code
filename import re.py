import re
import requests
import pandas as pd
from bs4 import BeautifulSoup
from hashlib import sha256


# ============================================================
# 1. 数据来源：繁体 Wikisource《本草綱目/序例下》
# ============================================================

API_URL = "https://zh.wikisource.org/w/api.php"
PAGE_TITLE = "本草綱目/序例下"

params = {
    "action": "parse",
    "format": "json",
    "page": PAGE_TITLE,
    "prop": "text",
    "redirects": 1,
    "variant": "zh-hant"
}

headers = {
    "User-Agent": "GFN-essay-text-analysis/1.0"
}

r = requests.get(API_URL, params=params, headers=headers, timeout=20)
r.raise_for_status()

data = r.json()

if "error" in data:
    raise RuntimeError(f"API 返回错误：{data['error']}")

html = data["parse"]["text"]["*"]
soup = BeautifulSoup(html, "html.parser")

content = soup.select_one(".mw-parser-output")

if content is None:
    raise RuntimeError("未找到 .mw-parser-output，网页结构可能变化。")


# ============================================================
# 2. 去掉网页编辑按钮、脚注、脚本、目录等非正文成分
# ============================================================

remove_selectors = [
    ".mw-editsection",
    "sup.reference",
    "style",
    "script",
    ".noprint",
    ".toc",
    "#toc",
    ".metadata",
    ".printfooter",
    ".catlinks"
]

for selector in remove_selectors:
    for tag in content.select(selector):
        tag.decompose()


# ============================================================
# 3. 标题清洗与兼容
# ============================================================

def normalize_title(title: str) -> str:
    """
    统一标题格式：
    - 去掉空格、换行、编辑字样
    - 去掉 [编辑] 一类残留
    - 做一点简繁兼容
    """
    title = re.sub(r"\[.*?\]", "", title)
    title = title.replace("编辑", "")
    title = re.sub(r"\s+", "", title)

    # 简繁兼容，防止网页或环境返回简体
    replace_map = {
        "药": "藥",
        "饮": "飲",
        "妊娠禁忌": "妊娠禁忌",
        "服藥食忌": "服藥食忌",
        "服药食忌": "服藥食忌",
        "饮食禁忌": "飲食禁忌",
    }

    for src, tgt in replace_map.items():
        title = title.replace(src, tgt)

    return title.strip()


def get_heading_tag(node):
    """
    兼容两种 MediaWiki 结构：
    1. 旧结构：直接 h2
    2. 新结构：div.mw-heading2 > h2
    """
    if not hasattr(node, "name") or node.name is None:
        return None

    if re.fullmatch(r"h[1-6]", node.name):
        return node

    if node.name == "div":
        classes = node.get("class", [])
        if any(str(c).startswith("mw-heading") for c in classes):
            return node.find(re.compile(r"^h[1-6]$"), recursive=False)

    return None


def is_h2_heading(node) -> bool:
    h = get_heading_tag(node)
    return h is not None and h.name == "h2"


def get_h2_title(node) -> str:
    h = get_heading_tag(node)
    if h is None:
        return ""
    return normalize_title(h.get_text(" ", strip=True))


# ============================================================
# 4. 按二级标题 h2 切分章节
# ============================================================

sections = {}
current_title = None
current_text = []

for child in content.children:
    if is_h2_heading(child):
        if current_title is not None:
            sections[current_title] = "\n".join(current_text).strip()

        current_title = get_h2_title(child)
        current_text = []

    else:
        if current_title is not None:
            if hasattr(child, "get_text"):
                txt = child.get_text("\n", strip=True)
            else:
                txt = str(child).strip()

            txt = re.sub(r"\n{3,}", "\n\n", txt).strip()

            if txt:
                current_text.append(txt)

if current_title is not None:
    sections[current_title] = "\n".join(current_text).strip()


# 打印实际抓到的章节标题，方便排错
print("===== 实际抓到的章节标题 =====")
for title in sections:
    print(repr(title))


# ============================================================
# 5. 只选这三节
# ============================================================

target_sections = ["服藥食忌", "妊娠禁忌", "飲食禁忌"]
target_sections_norm = [normalize_title(s) for s in target_sections]

section_map = {normalize_title(k): k for k in sections.keys()}

missing = [s for s in target_sections_norm if s not in section_map]

if missing:
    print("\n===== 当前实际可用标题 =====")
    for k in sections:
        print(repr(k))

    raise ValueError(
        f"未找到这些章节：{missing}；请检查网页标题是否变化，"
        f"或者检查 MediaWiki HTML 结构是否又变化。"
    )

body_only_parts = []
with_titles_parts = []

for s in target_sections_norm:
    real_key = section_map[s]
    text = sections[real_key]

    body_only_parts.append(text)
    with_titles_parts.append(real_key + "\n" + text)

body_only = "\n\n".join(body_only_parts)
with_titles = "\n\n".join(with_titles_parts)


# ============================================================
# 6. 关键词统计
# ============================================================

terms = ["忌", "禁", "不可", "勿", "畏", "惡", "反", "毒", "殺人"]

def count_terms(text: str):
    return {
        term: len(re.findall(re.escape(term), text))
        for term in terms
    }


result = pd.DataFrame([
    {
        "统计范围": "三节标题+正文",
        **count_terms(with_titles)
    },
    {
        "统计范围": "仅三节正文",
        **count_terms(body_only)
    }
])

print("\n===== 关键词统计 =====")
print(result.to_string(index=False))


# ============================================================
# 7. 字数统计
# ============================================================

def count_all_chars(text: str) -> int:
    """字符数：包含标点、空格、换行。"""
    return len(text)


def count_nonspace_chars(text: str) -> int:
    """字符数：不含空格、换行、制表符。"""
    return len(re.sub(r"\s+", "", text))


def count_chinese_chars(text: str) -> int:
    """
    汉字数：不含标点、空格、换行。
    论文里说“一共多少字”，通常更建议用这个。
    """
    return len(re.findall(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]", text))


size_result = pd.DataFrame([
    {
        "统计范围": "三节标题+正文",
        "字符数_含标点换行": count_all_chars(with_titles),
        "字符数_不含空白": count_nonspace_chars(with_titles),
        "汉字数_不含标点": count_chinese_chars(with_titles)
    },
    {
        "统计范围": "仅三节正文",
        "字符数_含标点换行": count_all_chars(body_only),
        "字符数_不含空白": count_nonspace_chars(body_only),
        "汉字数_不含标点": count_chinese_chars(body_only)
    }
])

print("\n===== 字数统计 =====")
print(size_result.to_string(index=False))


# ============================================================
# 8. 输出文本指纹，方便复现时确认文本版本是否一致
# ============================================================

print("\n===== 文本指纹 =====")
print("正文字符数_含标点换行：", count_all_chars(body_only))
print("正文字符数_不含空白：", count_nonspace_chars(body_only))
print("正文汉字数_不含标点：", count_chinese_chars(body_only))
print("正文 SHA256：", sha256(body_only.encode("utf-8")).hexdigest())


# ============================================================
# 9. 抽取关键词上下文，方便论文核查
# ============================================================

for term in ["忌", "禁", "不可", "勿", "毒", "殺人"]:
    print(f"\n==== {term} 的上下文示例 ====")
    matches = list(re.finditer(re.escape(term), body_only))

    if not matches:
        print("未找到。")
        continue

    for m in matches[:10]:
        start = max(0, m.start() - 20)
        end = min(len(body_only), m.end() + 20)
        context = body_only[start:end].replace("\n", "")
        print(context)


# ============================================================
# 10. 可选：保存结果文件，方便后续论文检查
# ============================================================

with open("selected_sections.txt", "w", encoding="utf-8") as f:
    f.write(with_titles)

result.to_csv("keyword_counts.csv", index=False, encoding="utf-8-sig")
size_result.to_csv("text_size_stats.csv", index=False, encoding="utf-8-sig")

print("\n已保存：")
print("1. selected_sections.txt")
print("2. keyword_counts.csv")
print("3. text_size_stats.csv")