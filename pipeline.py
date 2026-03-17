import os
os.environ["CUDA_VISIBLE_DEVICES"] = "1"

import easyocr
import spacy
import re
import json
import sys
from pathlib import Path
from PIL import Image, ImageDraw, ImageFont


# ─────────────────────────────────────────────────────────────
# 1. OCR Text Correction
# ─────────────────────────────────────────────────────────────

def fix_ocr_text(lines: list) -> list:
    """
    Fix common EasyOCR misrecognitions per line.

    Fixes applied in order:
      1.  Colon inside email local part        ->  dot
      2a. Space immediately before '@'         ->  remove
          'user @gmail.com'  ->  'user@gmail.com'
      2.  Space inside email local part        ->  dot
          'manan mathur@...'  ->  'manan.mathur@...'
      3.  Space between domain and TLD         ->  dot
          'questoffices com'  ->  'questoffices.com'
      4.  Missing dot before TLD (only in email domain after '@')
          'questofficescom'   ->  'questoffices.com'
      5.  Missing dot after WWW
      6.  Missing :// after http(s)
      7.  Colon/semicolon used as punctuation in company names  ->  remove
          'Quest Coworks Pvt: Ltd:'  ->  'Quest Coworks Pvt. Ltd.'
      8.  Malformed www URL (missing dot / space / comma separator)
      9.  Comma misread as dot in domain context
      10. OCR misreads 'www.' as 'Ww' (two w's, dot dropped)
          'Wwbvmsevents.com'  ->  'www.bvmsevents.com'
    """
    fixed = []
    for line in lines:

        # Fix 1 — colon inside local part immediately before '@'
        line = re.sub(
            r'([A-Za-z0-9._%+\-]+):([A-Za-z0-9._%+\-]+@)',
            r'\1.\2',
            line
        )

        # Fix 2a — remove space immediately before '@'
        #   'amitkumthekar007 @gmail.com'  ->  'amitkumthekar007@gmail.com'
        #   'amit kumar @gmail.com' after this -> 'amit kumar@gmail.com'
        #   Must run BEFORE Fix 2 so Fix 2 can then merge a split local part.
        line = re.sub(r'([A-Za-z0-9._%+\-])\s+@([A-Za-z0-9.\-])', r'\1@\2', line)

        # Fix 2 — space inside email local part (before '@')
        #   'manan mathur@...'  ->  'manan.mathur@...'
        #   'amit kumar@gmail.com' (after Fix 2a) -> 'amit.kumar@gmail.com'
        line = re.sub(
            r'([A-Za-z0-9._%+\-]+)\s+([A-Za-z0-9._%+\-]+@)',
            r'\1.\2',
            line
        )

        # Fix 3 — space between domain body and TLD (after '@')
        line = re.sub(
            r'(@[A-Za-z0-9.\-]+)\s+\.?([A-Za-z]{2,6})\b',
            lambda m: m.group(1).rstrip('.') + '.' + m.group(2),
            line
        )

        # Fix 4 — 修复 email 域名里 TLD 前的错误分隔符
        #   分隔符可能是：特殊字符（,|_!空格）或 OCR 把 '.' 误读为 'l'/'L'
        #   'james.anderson@emaillcom' -> 'james.anderson@email.com'
        #   'user@hotmail,com'         -> 'user@hotmail.com'
        #   'user@gmail|com'           -> 'user@gmail.com'
        #   不改动：'user@bell.com', 'user@gmail.com'（已有正确点）
        if '@' in line:
            _tlds = r'(com|net|org|edu|io|co|cn|dev|app|ai|info|biz)'
            def _fix_email_domain(m):
                at_domain = m.group(0)
                # 已有合法 TLD 点 -> 不改
                last_dot = at_domain.rfind('.')
                if last_dot > 0:
                    if re.match(_tlds + r'$', at_domain[last_dot+1:], re.I):
                        return at_domain
                # 特殊字符分隔符（非字母数字连字符）+ TLD
                fixed = re.sub(
                    r'[^A-Za-z0-9\-]' + _tlds + r'$',
                    lambda mm: '.' + mm.group(1),
                    at_domain, flags=re.I
                )
                if fixed != at_domain:
                    return fixed
                # l/L 作为点的替代（OCR 把 '.' 误读为 l/L）+ TLD
                fixed = re.sub(
                    r'[lL]' + _tlds + r'$',
                    lambda mm: '.' + mm.group(1),
                    at_domain, flags=re.I
                )
                if fixed != at_domain:
                    return fixed
                # 域名末尾缺点（如 internautsio -> internauts.io）
                # 在最后一个字母与 TLD 之间插点
                fixed = re.sub(
                    r'([A-Za-z0-9])' + _tlds + r'$',
                    lambda mm: mm.group(1) + '.' + mm.group(2),
                    at_domain, flags=re.I
                )
                return fixed
            line = re.sub(
                r'@[A-Za-z0-9][A-Za-z0-9.\-,|_ !]*[A-Za-z]',
                _fix_email_domain, line, flags=re.I
            )

        # Fix 5 — missing dot after WWW (case-insensitive)
        line = re.sub(r'(?i)\bwww([A-Za-z0-9])', r'www.\1', line)

        # Fix 6 — missing :// after http/https
        line = re.sub(r'\b(https?)([A-Za-z])', r'\1://\2', line)

        # Fix 7 — trailing colon/semicolon after 'Pvt', 'Ltd', 'Inc', etc.
        line = re.sub(r'\b(Pvt|Ltd|Inc|Corp|Co)[:\;]', r'\1.', line)

        # Fix 7b — 行尾多余的分号/冒号（如 'CHIPOTLE MEXICAN GRILL;'）
        line = re.sub(r'[;:,]+\s*$', '', line)

        # Fix 8 — malformed www URL: missing dot, comma-as-dot, space-separated
        #   'WWWSIXONICTECH,COM'  ->  'www.SIXONICTECH.COM'
        #   'WWW SIXONICTECH COM' ->  'www.SIXONICTECH.COM'
        #   'WWW,SIXONICTECH.COM' ->  'www.SIXONICTECH.COM'
        line = re.sub(
            r'(?i)\bWWW[\s,.]?([A-Za-z0-9][A-Za-z0-9\-]*)[ ,.]([A-Za-z]{2,6})\b',
            lambda m: 'www.' + m.group(1) + '.' + m.group(2),
            line
        )

        # Fix 8b — www URL 末尾 TLD 前缺点（如 'WWW.circadecom' / 'www sekelassociatescom'）
        if re.search(r'\bwww[\. ]', line, re.I):
            # 先把 'www space' 统一成 'www.'（Fix 8 只处理有两段的形式）
            line = re.sub(r'\bwww\s+([A-Za-z])', r'www.\1', line, flags=re.I)
            _tlds8b = r'(com|net|org|edu|io|co|cn|dev|app|ai|info|biz)'
            def _fix_www_tld(m):
                url = m.group(0)
                last_dot = url.rfind('.')
                if last_dot > 0 and re.match(_tlds8b + r'$', url[last_dot+1:], re.I):
                    return url
                return re.sub(
                    r'([A-Za-z0-9])' + _tlds8b + r'$',
                    lambda mm: mm.group(1) + '.' + mm.group(2),
                    url, flags=re.I
                )
            line = re.sub(r'\bwww\.[A-Za-z0-9][A-Za-z0-9\.\-]+', _fix_www_tld, line, flags=re.I)

        # Fix 9 — comma misread as dot in domain/URL context (non-email lines)
        #   'sixonictech,com'  ->  'sixonictech.com'
        if ',' in line and '@' not in line:
            line = re.sub(
                r'(?i)([A-Za-z0-9\-]+),([A-Za-z]{2,6})(?=\s|[^A-Za-z]|$)',
                r'\1.\2',
                line
            )

        # Fix 10 — OCR misreads 'www.' as 'Ww' (two w's, dot dropped)
        #   'Wwbvmsevents.com'  ->  'www.bvmsevents.com'
        #   Excludes 'Www...' (three w's) which is handled by Fix 5
        line = re.sub(
            r'\bWw(?!w)([A-Za-z0-9][A-Za-z0-9\-]+\.[A-Za-z]{2,6})\b',
            lambda m: 'www.' + m.group(1),
            line
        )

        # Fix 11 — 行首 'l'（小写L）被 OCR 误读为 'I'
        line = re.sub(
            r'^l([a-z]{1,9})(\s+[A-Z])',
            lambda m: 'I' + m.group(1) + m.group(2),
            line
        )

        # Fix 12 — OCR 大小写混乱的职位词规范化（如 'ACcoUnT' -> 'Account'）
        # 如果某个词忽略大小写后匹配已知职位词，但原词不是纯大写/纯小写/首字母大写
        _title_norm = {
            t.lower(): t for t in [
                'Account', 'Accountant', 'Executive', 'Manager', 'Director',
                'Engineer', 'Analyst', 'Consultant', 'Specialist', 'Associate',
                'President', 'Officer', 'Supervisor', 'Coordinator', 'Representative',
                'Marketing', 'Operations', 'Development', 'Technical', 'Customer',
                'Regional', 'National', 'General', 'Business', 'Senior', 'Junior',
            ]
        }
        def _is_garbled_case(w):
            """检测词的大小写是否混乱（既不是全大写、全小写、也不是首字母大写）"""
            return (len(w) >= 4 and not w.isupper() and not w.islower()
                    and not (w[0].isupper() and w[1:].islower()))
        tokens_12 = line.split()
        tokens_12 = [
            _title_norm.get(t.lower(), t) if _is_garbled_case(t) and t.lower() in _title_norm else t
            for t in tokens_12
        ]
        line = ' '.join(tokens_12)

        # Fix 14 — 间隔排列的首字母名（如 'B 0 B PHILLIPS' -> 'BOB PHILLIPS'）
        # OCR 常把 O 识别为 0，且有些名片把名字字母间加空格
        # 条件：行首有 2+ 个单字符（A-Z 或 0）用空格分隔，后跟一个普通单词
        _spaced_initials = re.match(
            r'^((?:[A-Z0-9]\s+){2,})([A-Z][A-Z][A-Za-z]*.*)$', line)
        if _spaced_initials:
            _ini = _spaced_initials.group(1).replace('0', 'O').replace(' ', '')
            _rest = _spaced_initials.group(2)
            line = _ini + ' ' + _rest

        # Fix 13 — 独立域名行末尾 TLD 前缺点（如 'HUMMINGBIRD COM' -> 'HUMMINGBIRD.COM'）
        # 条件：整行只有 1-2 个词，末尾词是 TLD，不含 @ 或 www
        if not re.search(r'[@]|\bwww\b', line, re.I):
            _tld13 = r'\b(com|net|org|edu|io|co|cn|dev|app|ai|biz|info)\b'
            toks13 = line.strip().split()
            if (len(toks13) == 2
                    and re.match(_tld13 + r'$', toks13[-1], re.I)
                    and re.match(r'^[A-Za-z0-9][A-Za-z0-9\-]+$', toks13[-2])):
                line = ' '.join(toks13[:-1]) + '.' + toks13[-1]

        fixed.append(line)

    # ── Fix 15b: all-caps 单词 OCR 断字（如 'STANFOR D' / 'STANFO RD'）───────────────
    # 条件：行首是全大写词（3+ chars），紧接 1-3 个大写字母的碎片，之后是别的内容
    # 'STANFOR D Jeonghun Noh' -> 'STANFORD Jeonghun Noh'
    # 'STANFO RD JiM KENT'    -> 'STANFORD JiM KENT'
    _broken_caps = re.compile(r'^([A-Z]{3,})\s+([A-Z]{1,3})\s+(.+)$')
    def _fix_broken_caps(line):
        m = _broken_caps.match(line.strip())
        if not m: return line
        frag = m.group(2)  # 碎片（如 'D' 或 'RD'）
        rest = m.group(3)
        # 碎片必须短（1-3 char），且紧接的内容不是纯大写词（那是真正的多词公司名）
        # 排除：'COMPUTER FORUM ...' 中 FORUM 是真实词（4+ chars）
        if len(frag) > 3: return line
        return m.group(1) + frag + ' ' + rest
    fixed = [_fix_broken_caps(line) for line in fixed]

    # ── Fix 15e: 混合大小写OCR噪点（如 'JiM' -> 'JIM'）────────────────────────────────
    # 若单词中大写字母 >= 2 且小写字母 <= 1 且全为字母 -> 全转大写
    def _fix_mixed_caps_word(word):
        if not word.isalpha() or len(word) < 2: return word
        uppers = sum(1 for c in word if c.isupper())
        lowers = sum(1 for c in word if c.islower())
        if uppers >= 2 and lowers <= 1 and uppers > lowers:
            return word.upper()
        return word
    fixed = [
        ' '.join(_fix_mixed_caps_word(w) for w in line.split())
        for line in fixed
    ]

    # ── Fix 15d: 全大写公司名前缀 + 地址/内容后缀（如 'COMPUTER FORUM Packard Bldg'）─────
    # 条件：行首是 1-3 个全大写词，紧接的内容以数字或已知地址词开头
    _allcaps_addr_split = re.compile(
        r'^([A-Z]{2,}(?:\s+[A-Z]{2,}){0,2})\s+'
        r'(\d+.+|Packard|Room|Rm\b|Bldg\b|Floor|Suite|Ste\b|'
        r'Electrical|Mechanical|Chemical|Civil|Biomedical|Computer|'
        r'Department|Division|School|College|Institute|Faculty)'
        r'(.*)$')
    new_fixed = []
    for line in fixed:
        m = _allcaps_addr_split.match(line.strip())
        if m:
            new_fixed.append(m.group(1))          # 公司名
            new_fixed.append((m.group(2) + m.group(3)).strip())  # 地址/内容
        else:
            new_fixed.append(line)
    fixed = new_fixed

    # ── Fix 15c: 'Ph: D.' / 'Ph. D.' -> 'Ph.D.' normalize ──────────────────────────────
    fixed = [
        re.sub(r'\bPh[:\.]\s*D\.\s*', 'Ph.D. ', line)
        for line in fixed
    ]

    # ── Fix 15: 空格分隔的多词 URL（如 'cardinalcareers stanford edu'）──────────────────
    # 条件：全小写，无标点，末词是已知 TLD -> 用点连接所有词
    _BROKEN_URL_TLD = re.compile(
        r'^([a-z0-9][a-z0-9\-]*)(?:\s+[a-z0-9][a-z0-9\-]*)+\s+(com|net|org|edu|gov|io|ai|app|dev)$')
    fixed = [
        '.'.join(line.split()) if _BROKEN_URL_TLD.match(line.strip())
        else line
        for line in fixed
    ]


    return fixed


# 职位行前缀修饰词（出现在职位前、看起来像名字但其实是职位描述的词）
# 如 'Engineering Group Manager' -> 'Engineering Group' 不是人名
_title_modifier_words = re.compile(
    r'^(Engineering|Technical|Senior|Junior|Principal|Lead|Associate|'
    r'Regional|National|Global|General|Chief|Head|Group|Team|'
    r'Software|Hardware|Systems?|Network|Data|Cloud|Product|Project|'
    r'Business|Operations?|Field|Corporate|Strategic|'
    r'Commercial|Industrial|Research|Development|Quality|'
    r'Marketing|Sales|Customer|Service|Support)$', re.I)


def _split_name_title(line: str, title_re) -> tuple:
    """若行内包含 '人名词 + 职位词' 混合，返回 (name_part, title_part)，否则返回 (None, None)。
    示例：'Bernard Desarnauts Founder & CEO' -> ('Bernard Desarnauts', 'Founder & CEO')
    """
    tokens = line.split()
    if len(tokens) < 3:
        return None, None
    # 找到第一个职位词的位置
    for i, tok in enumerate(tokens):
        clean = re.sub(r'[^A-Za-z]', '', tok)
        if not clean:
            continue
        if title_re.match(clean):
            if i == 0:
                return None, None  # 整行都是职位
            name_part  = ' '.join(tokens[:i]).strip().rstrip('&,')
            title_part = ' '.join(tokens[i:]).strip()
            # 名字部分：必须有 >= 2 词，每词首字母大写，无数字
            name_words = name_part.split()
            # 若 name_part 所有词都是职位修饰词（如 'Engineering Group'），
            # 则整行是职位行，不拆分
            if all(_title_modifier_words.match(w) for w in name_words):
                return None, None
            # 允许单字母首字母缩写（如 'K.' 'J.'），剥去标点后检查
            def _name_word_ok(w):
                alpha = re.sub(r'[^A-Za-z]', '', w)
                if not alpha: return False
                if len(alpha) == 1: return alpha.isupper()  # 单字母缩写
                return bool(re.match(r'^[A-Z][a-zA-Z]+$', alpha))
            if (len(name_words) >= 2
                    and all(_name_word_ok(w) for w in name_words)
                    and not re.search(r'\d', name_part)):
                return name_part, title_part
            return None, None
    return None, None


# ─────────────────────────────────────────────────────────────
# 2. OCR 结果预处理：基于坐标合并同行 text box
# ─────────────────────────────────────────────────────────────

def merge_ocr_results(
    results: list,
    y_tolerance_ratio: float = 0.5,
    x_gap_ratio: float = 2.0,
) -> list:
    """
    将 EasyOCR 输出的 (bbox, text, conf) 列表按视觉行合并。

    合并策略分两个阶段：

    阶段1 — 垂直聚类：
      cy 差值 < box 平均高度 * y_tolerance_ratio 则归为候选同行。

    阶段2 — 水平切分：
      同一候选行内，相邻两个 box 的水平间距 (gap = 左box右边界 到 右box左边界)
      若超过 avg_h * x_gap_ratio，则视为列分隔，切断合并。
      例：logo 字母 'N' 和正文 '7764 0' cy 相近但水平距离很远，
      切断后各自独立输出，不会污染后续分类逻辑。

    参数：
      y_tolerance_ratio : cy差/avg_h 阈值，默认 0.5
      x_gap_ratio       : 水平gap/avg_h 阈值，默认 2.0
                          调大则更宽松（更多box合并），
                          调小则更严格（更多box保持独立）。

    返回与原始格式相同的 list[(bbox, text, conf)]。
    """
    if not results:
        return results

    def box_metrics(bbox):
        ys = [p[1] for p in bbox]
        xs = [p[0] for p in bbox]
        cy = (min(ys) + max(ys)) / 2
        h  = max(ys) - min(ys)
        x0 = min(xs)
        x1 = max(xs)
        return cy, h, x0, x1

    annotated = []
    for (bbox, text, conf) in results:
        cy, h, x0, x1 = box_metrics(bbox)
        annotated.append((cy, h, x0, x1, bbox, text, conf))

    # ── 阶段1：按 cy 贪心聚类到候选行 ───────────────────────
    annotated.sort(key=lambda r: r[0])

    cy_rows = []
    for item in annotated:
        cy, h = item[0], item[1]
        merged = False
        for row in cy_rows:
            row_cy = sum(r[0] for r in row) / len(row)
            row_h  = sum(r[1] for r in row) / len(row)
            if abs(cy - row_cy) < row_h * y_tolerance_ratio:
                row.append(item)
                merged = True
                break
        if not merged:
            cy_rows.append([item])

    # ── 阶段2：同一候选行内按水平间距切分 token 组 ──────────
    merged_results = []

    for row in cy_rows:
        row.sort(key=lambda r: r[2])   # 按 x0 从左到右排序

        avg_h     = sum(r[1] for r in row) / len(row)
        threshold = avg_h * x_gap_ratio

        # 将候选行切分成若干 token 组
        groups        = []
        current_group = [row[0]]

        for i in range(1, len(row)):
            prev_x1 = current_group[-1][3]   # 上一个 box 的右边界 x1
            cur_x0  = row[i][2]              # 当前 box 的左边界 x0
            gap     = cur_x0 - prev_x1

            if gap > threshold:
                # 水平间距超过阈值 -> 切断，开新组
                groups.append(current_group)
                current_group = [row[i]]
            else:
                current_group.append(row[i])
        groups.append(current_group)

        # 每个 token 组输出为一条独立记录
        for group in groups:
            texts  = [r[5] for r in group]
            confs  = [r[6] for r in group]
            bboxes = [r[4] for r in group]

            merged_text = ' '.join(texts)
            merged_conf = min(confs)

            all_pts = [pt for bbox in bboxes for pt in bbox]
            xs = [p[0] for p in all_pts]
            ys = [p[1] for p in all_pts]
            merged_bbox = [
                [min(xs), min(ys)],
                [max(xs), min(ys)],
                [max(xs), max(ys)],
                [min(xs), max(ys)],
            ]
            merged_results.append((merged_bbox, merged_text, merged_conf))

    return merged_results


# ─────────────────────────────────────────────────────────────
# 3. Annotated Image Output
# ─────────────────────────────────────────────────────────────

def draw_ocr_boxes(image_path: str, results: list) -> str:
    """
    Draw OCR bounding boxes and confidence labels on the original image,
    save as *_annotated.jpg.

    Color coding by confidence:
        >= 80%  green
        >= 50%  orange
        <  50%  red
    """
    img  = Image.open(image_path).convert("RGB")
    draw = ImageDraw.Draw(img)

    font_size = max(16, img.width // 40)
    font = None
    for fc in [
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "/System/Library/Fonts/Supplemental/Arial.ttf",
        "C:/Windows/Fonts/arial.ttf",
    ]:
        if Path(fc).exists():
            try:
                font = ImageFont.truetype(fc, font_size)
                break
            except Exception:
                pass
    if font is None:
        font = ImageFont.load_default()

    line_width = max(2, img.width // 300)

    for (bbox, text, conf) in results:
        pts = [(int(p[0]), int(p[1])) for p in bbox]

        if conf >= 0.8:
            color = (0, 220, 80)
        elif conf >= 0.5:
            color = (255, 165, 0)
        else:
            color = (220, 50, 50)

        for i in range(line_width):
            draw.polygon([(x + i, y + i) for x, y in pts], outline=color)

        label = f"{text}  ({conf:.0%})"
        tx, ty = pts[0]
        try:
            bb = draw.textbbox((tx, ty), label, font=font)
            tw, th = bb[2] - bb[0], bb[3] - bb[1]
        except AttributeError:
            tw, th = draw.textsize(label, font=font)

        pad = 3
        draw.rectangle(
            [tx - pad, ty - th - pad * 2, tx + tw + pad, ty],
            fill=(30, 30, 30)
        )
        draw.text((tx, ty - th - pad), label, fill=(255, 255, 255), font=font)

    out_path = Path(image_path).stem + "_annotated.jpg"
    img.save(out_path, quality=95)
    print(f"    Annotated image saved -> {out_path}")
    return out_path


# ─────────────────────────────────────────────────────────────
# 4. Information Classification
# ─────────────────────────────────────────────────────────────

def _partition(lines: list, predicate) -> tuple:
    """
    Split *lines* into (matched, unmatched) based on predicate.
    Preserves original order in both output lists.
    """
    matched   = [l for l in lines if     predicate(l)]
    unmatched = [l for l in lines if not predicate(l)]

    return matched, unmatched


def classify_card_info(
    lines: list,
    tagged_lines: list = None,
    name_hints: list = None,
    company_hints: list = None,
) -> dict:
    """
    Classify corrected OCR lines into structured business card fields
    using a consuming pipeline.

    Priority order (highest -> lowest):
        0. label-value  — lines containing Tel/Cell/Mobile/Email labels
        1. email        — lines containing a valid email address
        2. phone        — lines containing a phone number
        3. website      — lines containing a URL / domain
        4. job_title    — lines whose tokens match a title keyword exactly
        5. company      — lines containing a company-type suffix
        6. address      — consecutive lines forming a street address block
        7. name         — first remaining short line that looks like a person name

    name_hints : list of str, optional
        可配置人名词表。若某行文本包含词表中的任意词（大小写不敏感、词边界匹配），
        则 _is_valid_name 直接返回 True，跳过后续所有 NLP 验证。
        示例：['Manan', 'Rahul', 'Priya']

    company_hints : list of str, optional
        可配置公司名词表。若某行文本包含词表中的任意词（大小写不敏感、词边界匹配），
        则直接识别为公司名，优先于 suffix 规则。
        示例：['Venkatesh', 'SIXONIC']
    """
    lines = fix_ocr_text(lines)

    # ── 将 name_hints 编译为正则，供 _is_valid_name 使用 ──────────
    _name_hints_re = None
    if name_hints:
        pattern = r'\b(' + '|'.join(re.escape(w) for w in name_hints) + r')\b'
        _name_hints_re = re.compile(pattern, re.I)

    # ── 将 company_hints 编译为正则 ───────────────────────────
    _company_hints_re = None
    if company_hints:
        pattern = r'\b(' + '|'.join(re.escape(w) for w in company_hints) + r')\b'
        _company_hints_re = re.compile(pattern, re.I)

    # ── Shared patterns ──────────────────────────────────────
    email_pattern = re.compile(
        r'[A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,}', re.I)

    phone_pattern = re.compile(
        r'(?<!\d)'
        r'(?:\+?\d{1,3}[\s\-.])?'
        r'(?:\(?\d{2,5}\)?[\s\-.])?'
        r'\d{3,5}[\s\-.]?\d{3,5}'
        r'(?:[\s\-.,/]\s*\d{3,8})*'
        r'(?!\d)'
    )

    # 已知电话标签前缀（整段前缀只含标签关键词），命中则不拆行
    _phone_label_prefix = re.compile(
        r'^\s*(Tel(?!e[a-z])\.?|Tele(?![a-z])|Telephone|Phone|Ph(?!o[a-z])(?!\.?\s*:?\s*[Dd]\.?\b)\.?|Cell|Mobile|Mob|'
        r'Fax|Direct|Dir|Home|Office|APPTS?|Appointments?|H|M|T|P|D|O)\s*[:\.]?\s*$',
        re.I
    )

    _title_token = re.compile(
        r'^(CEO|C\.E\.O\.|CTO|C\.T\.O\.|CFO|C\.F\.O\.|COO|C\.O\.O\.|CMO|C\.M\.O\.|'
        r'VP|V\.P\.|SVP|EVP|AVP|MD|GM|'
        r'Director|Manager|Engineer|Developer|Designer|Consultant|Analyst|'
        r'Counselor|Counsel|Advisor|Coach|Planner|Attorney|Lawyer|'
        r'Candidate|Fellow|Postdoc|Intern|Resident|Scholar|'
        r'President|Vice|Chairman|Chairwoman|Founder|Partner|Owner|'
        r'Head|Officer|Executive|Specialist|Architect|Lead|Principal|'
        r'Senior|Junior|Staff|Crew|'
        r'Supervisor|Coordinator|Administrator|Assistant|Secretary|Treasurer|'
        r'Account|Accounts|Accountant|'
        r'Sales|Marketing|Finance|Operations|Technical|Support|'
        r'Customer|Service|Project|Product|Business|Development|'
        r'Regional|National|Global|General|'
        r'Apprentice|Intern|Trainee|'
        r'Agents?|Canvassing|Convassing|Trader|Merchant|Dealer|Distributor|Supplier|'
        r'Relationship|Associate|Representative|Advisor|Broker|MGR|'
        r'Dentist|Doctor|Nurse|Therapist|Pharmacist|Physician|Surgeon|Technician|'
        r'Librarian|Archivist|Curator|Registrar|'
        r'Researcher|Scientist|Professor|Lecturer|Teacher|Instructor|'
        r'Writer|Editor|Reporter|Journalist|Photographer|Artist|Designer|'
        r'总裁|董事长|总经理|经理|工程师|设计师|顾问|总监|主任|助理|销售|市场)$',
        re.I)

    def has_title_token(line: str) -> bool:
        # Strip surrounding brackets/parens and trailing commas/semicolons from each token
        # so '(Managing Director)' -> tokens ['Managing', 'Director'] -> hit
        # and 'Counselor,' -> 'Counselor' -> hit
        def _clean(tok):
            return re.sub(r'^[\(\[]+|[\)\],;:\.]+$', '', tok)
        return any(_title_token.match(_clean(tok))
                   for tok in re.split(r'[\s,;/]+', line)
                   if _clean(tok))

    # 地址特征：两套模式
    # Part A: 地址类型词，用 re.I（支持 AVENUE/avenue/Avenue）
    _addr_words_ci = re.compile(
        r'\b(Floor|Rd|Road|Street|St|Ave|Avenue|Lane|Ln|Blvd|Path|Wadi|'
        r'Nagar|Caves|Chakala|Andheri|Bandra|Mumbai|Delhi|Pune|Sangli|Mah|'
        r'Park|Plaza|Tower|Building|Complex|Centre|Center|Hospital|'
        r'Real|Camino|Alto|Vista|Mesa|Canyon|Creek|Grove|Hills?|Lake|'
        r'Dr\.|Drive|Ct|Court|Pl|Place|Way|Walk|Mall|Pkwy|Parkway|Suite|Ste|Apt|'
        r'Bldg|Blk|Rm|Room|Terrace|Terr|'
        r'Cambridge|London|Oxford|Manchester|Birmingham|Edinburgh|Glasgow|'
        r'Belgium|Netherlands|Germany|France|Italy|Spain|Sweden|Denmark|'
        r'Norway|Finland|Austria|Switzerland|Portugal|Poland|Gent|Brussels|'
        r'Amsterdam|Berlin|Paris|Rome|Madrid|Barcelona|Vienna|Zurich)\b',
        re.I)
    # Part B: 州名/国家代码，精确大写匹配（防止 'in/or' 介词误判）
    _addr_state_exact = re.compile(
        r'(?<![A-Za-z])(CA|NY|TX|FL|IL|PA|OH|GA|NC|MI|WA|CO|AZ|MA|TN|MO|MD|WI|MN|'
        r'UK|GB|USA|UAE|AU|NZ|SG|HK|JP|DE|FR|NL|SE|NO|DK|FI)(?![A-Za-z])')
    def address_hint(line):
        # 排除子弹点分隔的城市列表行（如 'Gent • Boston • Hong Kong • Sydney'）
        # 这类行是名片底部的办公室城市装饰行，不是地址
        bullet_sep = re.findall(r'[\*•·\|]', line)
        if len(bullet_sep) >= 2:
            return False
        return bool(
            _addr_words_ci.search(line)
            or _addr_state_exact.search(line)
            or re.search(r'\b\d{5,6}\b', line)
            or re.search(r'\b\d{3}\s\d{3}\b', line)
            or re.search(r',\s*[A-Z]{2,3}\b', line)
            or re.match(r'^\d{1,5}\s+[A-Za-z]', line.strip())  # 门牌号开头
        )

    address_skip = re.compile(
        r'\b(St|Ave|Rd|Blvd|Dr|Ln|Way|Ct|Pl|Wadi|Path|Nagar|Road|Floor|'
        r'Opp|Hospital|Caves|East|West|North|South|Mumbai|Delhi|Sangli|'
        r'Box|Post|城|路|街|号)\b',
        re.I)

    result = {
        "name":      None,
        "email":     [],
        "phone":     [],
        "website":   [],
        "job_title": None,
        "company":   None,
        "address":   None,
    }

    # ════════════════════════════════════════════════════════════
    # ── Step -2: 全大写列合并行拆分（如 'STANFORD CHRIS POHALSKI'）──────────
    # OCR 有时把左栏全大写公司名和右栏全大写人名合并成一行。
    # 同步更新 tagged_lines（使拆出的两部分共享原 bbox）。
    def _split_allcaps_columns(line):
        words = line.strip().split()
        _caps_word = re.compile(r'^[A-Z]{2,15}$')
        # Case A: 全大写多词（如 'STANFORD CHRIS POHALSKI'）-> 末2词为名字
        if (len(words) >= 3 and line.strip() == line.strip().upper()
                and all(_caps_word.match(w) for w in words)
                and all(w.isalpha() for w in words)):
            return [' '.join(words[:-2]), ' '.join(words[-2:])]
        # Case B: 全大写前缀 + title-case 名字（如 'STANFORD Jeonghun Noh'）
        # 首词全大写（3+ chars），其余词是 title-case -> 拆开
        # 排除：后缀含学科/部门词（如 'Electrical Engineering'）
        _tc_word = re.compile(r'^[A-Z][a-z]+')
        _dept_word = re.compile(
            r'^(Engineering|Sciences?|Studies|Department|Division|Management|'
            r'Technology|Technologies|Systems?|Computing|Mathematics|Physics|'
            r'Chemistry|Biology|Economics|Finance|Accounting|Administration|'
            r'Communications?|Laboratory|Center|Centre|Institute|School|'
            r'College|Faculty|Program|Research|Development|Operations?|'
            r'Services?|Forum|Group|Team|Partners?|Associates?|Solutions?)$', re.I)
        if (len(words) >= 3
                and _caps_word.match(words[0]) and words[0].isalpha()
                and all(_tc_word.match(w) for w in words[1:])
                and not any(w in ('of', 'for', 'and', 'the', 'at', 'in') for w in words)
                and not any(_dept_word.match(w) for w in words[1:])):
            return [words[0], ' '.join(words[1:])]
        return [line]

    _split2 = []
    for _ln in lines:
        _split2.extend(_split_allcaps_columns(_ln))
    lines = _split2

    if tagged_lines:
        _new_tagged2 = []
        for (_txt, _bbox) in tagged_lines:
            _ft2 = fix_ocr_text([_txt])[0]
            for _p in _split_allcaps_columns(_ft2):
                _new_tagged2.append((_p, _bbox))
        tagged_lines = _new_tagged2

    # ── Step -1: 拆分"文字 + 电话"混合行 ────────────────────
    # 若一行电话号码前存在非电话标签的纯文字前缀，则拆成两行。
    # 例：'Canvassing Agents 9822238039' -> ['Canvassing Agents', '9822238039']
    #
    # 不拆的情况：
    #   - 前缀是已知电话标签（Tel/Cell/Mobile/Fax/M/T/P 等）
    #   - 前缀含数字（可能是地址门牌）
    #   - 行内没有电话号码
    # ════════════════════════════════════════════════════════════
    def _split_text_phone(line: str) -> list:
        m = phone_pattern.search(line)
        if not m:
            return [line]

        prefix     = line[:m.start()].strip()
        phone_part = line[m.start():].strip()

        # 没有前缀，不拆
        if not prefix:
            return [line]

        # 前缀是已知电话标签，不拆
        if _phone_label_prefix.match(prefix):
            return [line]

        # 前缀含数字（地址门牌等），不拆
        if re.search(r'\d', prefix):
            return [line]

        # 电话部分如果是美国 zip+4（\d{5}-\d{4}），则是地址的一部分，不拆
        if re.match(r'^\d{5}-\d{4}$', phone_part.strip()):
            return [line]

        # 纯文字非标签前缀 -> 拆分为两行
        # 前缀末尾可能残留标签词（如 'VIJAY CHANDRASEKHAR Phone:'），剥离
        _label_kw = re.compile(
            r'\s*\b(Tel\.?|Tele|Phone|Cell|Mobile|Mob|Fax|Email|E-mail|E\.mail)\s*[:\.]?\s*$',
            re.I)
        prefix = _label_kw.sub('', prefix).strip()
        if not prefix:
            return [line]
        return [prefix, phone_part]

    split_lines = []
    for line in lines:
        split_lines.extend(_split_text_phone(line))
    lines = split_lines

    # tagged_lines 同步拆分（拆出的新行复用原 bbox）
    if tagged_lines:
        new_tagged = []
        for (text, bbox) in tagged_lines:
            fixed_text = fix_ocr_text([text])[0]
            parts = _split_text_phone(fixed_text)
            for p in parts:
                new_tagged.append((p, bbox))
        tagged_lines = new_tagged

    remaining   = list(lines)
    seen_digits: set = set()   # shared by Step 0 and Step 2

    # ════════════════════════════════════════════════════════════
    # ── Step 0: 标签-值预处理 ────────────────────────────────
    # 必须在所有 _partition 之前运行，否则含 Email 标签的行
    # 会被 Step 1 整行消费，导致同行的 Tel/Cell 电话丢失。
    #
    # 处理两种情况：
    #   A. 同行多标签：'Tel: 0257 2223148, Cell : 9422283430 Email : x@y.com'
    #      -> 用标签作为分隔符切分，逐段提取
    #   B. 跨行单标签：'Cell :' (一行) + '9422283430' (下一行)
    #      -> 纯标签行匹配后查找相邻行的值
    # ════════════════════════════════════════════════════════════

    # 匹配标签关键词（含其后可选的冒号/空格），用于 split 切分
    # 标签切分：要求标签词后面紧跟 ':'/'.'/空格/行尾，不能紧跟字母
    # 防止 'Tel' 匹配 'Telecommunications'，'Add' 匹配 'Additional' 等
    _label_split = re.compile(
        r'\b(Tel(?!e[a-z])\.?|Tele(?:phone)?(?![a-z])|Phone|Ph(?!o[a-z])(?!\.?\s*:?\s*[Dd]\.?\b)\.?|Cell|Mobile|Mob|Fax|'
        r'Email|E-mail|E\.mail|Web(?:site)?|WWW|URL|'
        r'Skype|LinkedIn|WeChat|WhatsApp|Twitter|Facebook|Instagram|'
        r'Address|Addr|APPTS?|Appointments?|DIRECT|Direct|Direct\.?Line|DL)(?![a-zA-Z])\s*[:\.]?\s*',
        re.I
    )
    # 纯标签行（整行只有标签，没有实质内容）
    _label_only  = re.compile(
        r'^\s*(Tel\.?|Tele|Phone|Cell|Mobile|Mob|Fax|Email|E-mail|E\.mail)\s*[:\.]?\s*$',
        re.I
    )
    _inline_phone = re.compile(r'\+?\(?\d[\d\s\-\+\(\)\.]{5,}')

    tag_indices: set = set()

    for i, line in enumerate(remaining):

        # ── 情况 A：行内含标签，按标签切分 ──────────────────
        if _label_split.search(line):
            parts = _label_split.split(line)
            # split 结果结构: [前缀, 标签1, 值1, 标签2, 值2, ...]
            # parts[0] 是标签前的前缀（如 'VIJAY CHANDRASEKHAR '），需要保留
            prefix_part = parts[0].strip() if parts else ''
            it = iter(parts[1:])
            for label, value in zip(it, it):
                value = value.strip().rstrip(',;')
                # 对值单独修正（如 yahoocom -> yahoo.com）
                value = fix_ocr_text([value])[0]

                if re.match(r'(email|e-mail|e\.mail)', label, re.I):
                    _eval = value
                    if not email_pattern.search(_eval):
                        # 值为空时查找相邻行
                        for _j in [i + 1, i - 1]:
                            if 0 <= _j < len(remaining) and _j not in tag_indices:
                                _nval = fix_ocr_text([remaining[_j]])[0].strip()
                                if email_pattern.search(_nval):
                                    _eval = _nval
                                    tag_indices.add(_j)
                                    break
                    for e in email_pattern.findall(_eval):
                        if e not in result["email"]:
                            result["email"].append(e)
                elif re.match(r'(web(?:site)?|www|url)', label, re.I):
                    # Website/WWW/URL 标签 -> 提取网址，保留 www. 前缀
                    url_val = value.strip().rstrip(',;')
                    if not url_val:
                        # 值为空时查找相邻行
                        for _j in [i + 1, i - 1]:
                            if 0 <= _j < len(remaining) and _j not in tag_indices:
                                _nval = fix_ocr_text([remaining[_j]])[0].strip()
                                if _nval and not email_pattern.search(_nval) and not phone_pattern.search(_nval):
                                    url_val = _nval
                                    tag_indices.add(_j)
                                    break
                    if url_val:
                        if re.match(r'(www|url)', label, re.I) and not url_val.startswith('www.'):
                            url_val = 'www.' + url_val
                        if url_val not in result["website"]:
                            result["website"].append(url_val)
                else:
                    # Tel / Cell / Mobile / Fax -> 提取电话号码
                    # 先检查是否是 vanity 号码（含字母，如 1-888-VINTAGE）
                    _vanity = re.compile(
                        r'\b(1[-.]?)?'          # 可选国家码
                        r'(800|888|866|877|855|844|833|822)' # 免费前缀
                        r'[-.]?[A-Z0-9]{3,7}\b', re.I)
                    if _vanity.search(value):
                        phone_val = value.strip().rstrip(',;')
                        digits = re.sub(r'\D', '', phone_val)
                        key = digits if digits else phone_val.lower()
                        if key not in seen_digits:
                            seen_digits.add(key)
                            result["phone"].append(phone_val)
                    else:
                        for num in _inline_phone.findall(value):
                            num    = num.strip().rstrip(',;')
                            digits = re.sub(r'\D', '', num)
                            if len(digits) >= 6 and digits not in seen_digits:
                                seen_digits.add(digits)
                                result["phone"].append(num)

            # 若所有 label 的 value 均为空且无前缀（如独立的 'Phone' 行），
            # 则本次 Case A 未提取到有效信息，跳过消费，交由 Case B 处理
            _case_a_values = [p.strip() for p in parts[2::2]]
            _case_a_has_content = any(_case_a_values) or bool(prefix_part)
            if not _case_a_has_content:
                pass  # 不消费，让 Case B 来处理
            else:
                tag_indices.add(i)
                # 若标签前有非空前缀（如人名），将其作为独立行插回 remaining
                # 清除前缀末尾可能残留的标签关键词（如 'VIJAY CHANDRASEKHAR Phone:'）
                if prefix_part:
                    prefix_part = _label_split.sub('', prefix_part).strip().rstrip(':,')
                if prefix_part:
                    remaining[i] = prefix_part   # 替换原行为前缀，不加入 tag_indices
                    tag_indices.discard(i)        # 取消消费，让它继续参与后续步骤
                continue

        # ── 情况 B：纯标签行，查找相邻行的值 ────────────────
        m_only = _label_only.match(line)
        if m_only:
            label_kw = m_only.group(1).lower()
            for j in [i + 1, i - 1]:
                if j < 0 or j >= len(remaining) or j in tag_indices:
                    continue
                neighbor = fix_ocr_text([remaining[j]])[0]

                if re.match(r'(email|e-mail|e\.mail)', label_kw, re.I):
                    emails = email_pattern.findall(neighbor)
                    if emails:
                        for e in emails:
                            if e not in result["email"]:
                                result["email"].append(e)
                        tag_indices.update([i, j])
                        break
                else:
                    nums = _inline_phone.findall(neighbor)
                    valid = [n for n in nums if len(re.sub(r'\D', '', n)) >= 6]
                    if valid:
                        for num in valid:
                            num    = num.strip().rstrip(',;')
                            digits = re.sub(r'\D', '', num)
                            if len(digits) >= 6 and digits not in seen_digits:
                                seen_digits.add(digits)
                                result["phone"].append(num)
                        tag_indices.update([i, j])
                        # 不 break：继续检查另一侧邻行，可能有第二个电话号码

    # Step 0 消费的行从 remaining 中移除
    remaining = [l for idx, l in enumerate(remaining) if idx not in tag_indices]

    # ── Step 1: email ────────────────────────────────────────
    email_lines, remaining = _partition(remaining,
                                        lambda l: bool(email_pattern.search(l)))
    for line in email_lines:
        result["email"] += email_pattern.findall(line)
        # 同行内如果还有电话号码（如 'T: 770-391-9071, info@colorpro.com'），一并提取
        _inline_phones = phone_pattern.findall(line)
        for _ph in _inline_phones:
            _ph_clean = re.sub(r'\s+', ' ', _ph.strip()).rstrip('.,;')
            if _ph_clean not in result["phone"] and len(re.sub(r'\D', '', _ph_clean)) >= 7:
                result["phone"].append(_ph_clean)
    result["email"] = list(dict.fromkeys(result["email"]))

    # ── Step 2: phone ────────────────────────────────────────
    def is_phone_line(line: str) -> bool:
        if address_skip.search(line):
            return False
        # 若整行通过 address_hint（含州名/邮编），不当作电话行
        if address_hint(line):
            return False
        m = phone_pattern.search(line)
        if not m:
            return False
        digits = re.sub(r'\D', '', m.group())
        return len(digits) >= 8

    phone_lines, remaining = _partition(remaining, is_phone_line)
    # 排除美国 zip+4 邮编（\d{5}-\d{4}）被误识别为电话
    _zip4_pat = re.compile(r'^\d{5}-\d{4}$')
    for line in phone_lines:
        for match in phone_pattern.finditer(line):
            for part in re.split(r'[,/]', match.group()):
                part   = part.strip()
                if _zip4_pat.match(part):
                    continue
                digits = re.sub(r'\D', '', part)
                if len(digits) >= 8 and digits not in seen_digits:
                    seen_digits.add(digits)
                    result["phone"].append(part)

    # ── Step 3: website ──────────────────────────────────────
    explicit_url = re.compile(
        r'(?:https?://|www\.)[A-Za-z0-9.\-/_%?=&#@]+', re.I)
    bare_domain  = re.compile(
        r'\b[A-Za-z0-9](?:[A-Za-z0-9\-]*[A-Za-z0-9])?'
        r'(?:\.[A-Za-z0-9](?:[A-Za-z0-9\-]*[A-Za-z0-9])?)*'
        r'\.(?:com|net|org|edu|io|co|cn|dev|app|ai)\b', re.I)

    def is_website_line(line: str) -> bool:
        return bool(explicit_url.search(line) or bare_domain.search(line))

    website_lines, remaining = _partition(remaining, is_website_line)
    seen_urls: set = set()
    for line in website_lines:
        for url in (explicit_url.findall(line) + bare_domain.findall(line)):
            # 规范化：去掉 www. 前缀后作为去重 key，避免重复
            normalized = re.sub(r'^www\.', '', url.lower())
            if normalized not in seen_urls:
                seen_urls.add(normalized)
                result["website"].append(url)

    # ── Step 4: job title ────────────────────────────────────
    # 先检查是否有"人名 + 职位"混合行（如 'Bernard Desarnauts Founder & CEO'）
    # 若有，拆成独立的名字行和职位行
    _expanded_remaining = []
    for line in remaining:
        name_part, title_part = _split_name_title(line, _title_token)
        if name_part and title_part:
            _expanded_remaining.append(name_part)   # 名字行先入（保持位置）
            _expanded_remaining.append(title_part)  # 职位行后入
        else:
            _expanded_remaining.append(line)
    remaining = _expanded_remaining

    title_lines, remaining = _partition(remaining, has_title_token)
    # Record title bbox for Step 7 distance-based name sorting
    title_bbox = None
    if title_lines:
        # Strip surrounding brackets: '(Managing Director)' -> 'Managing Director'
        result["job_title"] = re.sub(r'^[\(\[]+\s*|\s*[\)\]]+$', '', title_lines[0]).strip()
        if tagged_lines:
            for (t, b) in tagged_lines:
                if fix_ocr_text([t])[0] == title_lines[0]:
                    title_bbox = b
                    break
            # 若 title 是从混合行拆分出来的（如 'CEO' 来自 'Joey K. Smith, CEO'），
            # 尝试通过包含关系找到原始行的 bbox
            if title_bbox is None:
                for (t, b) in tagged_lines:
                    if result["job_title"] in fix_ocr_text([t])[0]:
                        title_bbox = b
                        break

    # 记录所有被拆分行的 bbox 映射（name_part -> original bbox）
    # 用于 tagged_remaining 构建时为拆分出的 name_part 提供 bbox
    _split_bbox_map: dict = {}
    for line in list(remaining) + [result.get("job_title", "") or ""]:
        pass  # populated below during _expanded_remaining rebuild
    # 重新从 _pre_split_remaining 构建 split_bbox_map
    # _pre_split_remaining 在 Step 4 之前已被消费，但我们可以从 tagged_lines 逆推：
    # 对 tagged_lines 里每一行，若它能被 _split_name_title 拆分，
    # 则 name_part -> bbox
    if tagged_lines:
        for (t, b) in tagged_lines:
            t_fixed = fix_ocr_text([t])[0]
            _np, _tp = _split_name_title(t_fixed, _title_token)
            if _np and b:
                _split_bbox_map[_np] = b
    _LOWERCASE_OK = {'and', 'of', 'the', 'in', 'for', 'at', 'by', '&', '-', '.'}

    def _is_proper_case(line: str) -> bool:
        for tok in re.split(r'[\s,;.]+', line.strip()):
            word = re.sub(r'[^A-Za-z]', '', tok)
            if len(word) < 2:
                continue
            if word.lower() in _LOWERCASE_OK:
                continue
            if word.isupper() or word[0].isupper():
                continue
            return False
        return True

    _strong_suffix = re.compile(
        r'\b(Pvt|Ltd|Inc|Corp|LLP|LLC|Group|Solutions|Services|'
        r'Technologies|Infotech|Tech|Enterprises|Industries|Coworks|Offices|'
        r'Associates|Consultancy|Holdings|Ventures|Company|'
        r'International|Worldwide|Global|'
        r'Grill|Restaurant|Cafe|Kitchen|Foods?|Catering|Bakery|Bar|Bistro|'
        r'Travel|Tours?|Tourism|Airlines?|Airways|Logistics|Freight|Shipping|'
        r'Motors?|Auto|Automotive|Realty|Properties|Construction|'
        r'Hospital|Clinic|Medical|Health|Pharma|Labs?|Laboratory|'
        r'School|Academy|Institute|University|College|Education|'
        r'Bank|Finance|Insurance|Capital|Investment|Securities)\b',
        re.I)

    _weak_suffix = re.compile(
        r'(?<![A-Za-z]{2})(Traders?|Trading|Brokers?|Fruits|Exporters?|Importers?|Suppliers?)',
        re.I)

    def is_company_line(line: str) -> bool:
        # 超过6个词的行不可能是公司名（避免把普通长句识别为公司）
        _word_count = len(line.strip().split())
        if _word_count > 6:
            return False
        # 含货币符号或长句关键词的行不是公司名
        if re.search(r'[\$\£\€\¥]\d', line):
            return False
        _sentence_pattern = re.compile(
            r'\b(please|prior|avoid|cancel|notice|appointment|must|give|hours|fee|'
            r'least|notify|reschedule|reminder|confirmation|rebook)\b', re.I)
        if _sentence_pattern.search(line):
            return False
        # strong suffix 命中时直接返回，不检查大小写
        if _strong_suffix.search(line):
            return True
        is_all_caps = bool(re.match(r'^[A-Z0-9][A-Z0-9\s.\-&]+$', line.strip()))
        # 全大写单词（>=5字符）且只有1个词：可能是品牌名（BLUEWAVE、SIXONIC 等）
        # 排除：纯数字、常见缩写（不超过4字母的全大写更可能是缩写）
        if is_all_caps:
            tokens_caps = [t for t in re.split(r'[\s,;]+', line.strip()) if t]
            token_count = len(tokens_caps)
            only_alpha  = bool(re.match(r'^[A-Z]{5,}$', line.strip()))
            if token_count == 1 and only_alpha:
                return True   # 单个全大写品牌词，如 BLUEWAVE
            _action_words = re.compile(
                r'^(BUY|SELL|TRADE|CALL|VISIT|COME|JOIN|GET|TRY|USE|SEE|FIND|BOOK)$', re.I)
            _industry_caps = re.compile(
                r'\b(AIR(LIN|WAYS?|PORT)?|TRAVEL|TOURS?|SYSTEMS?|MOTORS?|FOODS?|'
                r'MEDIA|DIGITAL|GLOBAL|TECH|LABS?|GROUP|WORKS?|SOFT|NET|WEB|'
                r'CORP|FIRM|BRAND|MARK|POINT|WORLD|ZONE|HUB|LINK|CORE)\b', re.I)
            if not any(_action_words.match(t) for t in tokens_caps):
                # 3词以上全大写 -> 公司名
                if (3 <= token_count <= 4
                        and all(len(t) >= 3 and t.isalpha() for t in tokens_caps)):
                    return True
                # 2词全大写：需要含行业词（避免 MARGEE SHOOP / JIM WHITEHURST 误判）
                if (token_count == 2
                        and all(len(t) >= 3 and t.isalpha() for t in tokens_caps)
                        and _industry_caps.search(line)):
                    return True
        if not is_all_caps and not _is_proper_case(line):
            return False
        token_count = len([t for t in re.split(r'[\s,;]+', line.strip()) if t])
        if _weak_suffix.search(line) and token_count <= 4:
            return True
        return False

    # ── company_hints 优先匹配 ───────────────────────────────
    company_bbox = None
    if _company_hints_re:
        hint_lines, remaining = _partition(
            remaining, lambda l: bool(_company_hints_re.search(l)))
        if hint_lines:
            result["company"] = hint_lines[0].strip()
            if tagged_lines:
                for (t, b) in tagged_lines:
                    if fix_ocr_text([t])[0] == hint_lines[0].strip():
                        company_bbox = b
                        break

    # ── Step 5 + 5c: company 识别 + 续行合并 ──────────────────
    # 顺序扫描 remaining，找到第一个 company 行后，
    # 立即检查其后续行是否以 & / and / - 开头，是则合并。
    # 使用顺序扫描而非 _partition，保证续行紧跟在 company 行后面。
    if not result["company"]:
        _continuation = re.compile(r'^\s*(&|and\b|-)\s*', re.I)
        new_remaining = []
        i = 0
        while i < len(remaining):
            line = remaining[i]
            if not result["company"] and is_company_line(line):
                cleaned = re.sub(r'\b(Pvt|Ltd|Inc|Corp)[:\;]', r'\1.', line)
                result["company"] = cleaned.strip()
                # 记录 company 行的 bbox
                if tagged_lines and company_bbox is None:
                    for (t, b) in tagged_lines:
                        if fix_ocr_text([t])[0] == line.strip():
                            company_bbox = b
                            break
                i += 1
                # 连续合并以 & / and / - 开头的续行
                while i < len(remaining) and _continuation.match(remaining[i].strip()):
                    result["company"] += ' ' + remaining[i].strip()
                    i += 1
            else:
                new_remaining.append(line)
                i += 1
        remaining = new_remaining

    # ── Step 5.5: 称谓行预处理 (在 address 之前提取，避免 address_hint 吸入) ──
    # 如 'DR KELLY FOCHT MD': MD 匹配 address_hint 中的 Maryland 缩写
    # -> 在 Step 6 前把称谓+姓名行从 remaining 中移除
    _honorific_pre = re.compile(
        r'^(Dr\.?|Mr\.?|Mrs\.?|Ms\.?|Prof\.?|Rev\.?|Sir|'
        r'Capt\.?|Col\.?|Gen\.?|Lt\.)\s+'
        r'([A-Z][A-Za-z]+(?:\s+[A-Z][A-Za-z]+){0,3})'
        r'(?:\s+(?:PhD|MD|MBA|MSc|BSc|BA|MA|JD|DDS|DVM|DO|RN|CPA|PE|FACHE))*\s*$',
        re.I
    )
    _honorific_lines = []
    _non_honorific   = []
    for line in remaining:
        m_pre = _honorific_pre.match(line.strip())
        if m_pre:
            name_words_pre = m_pre.group(2).strip().split()
            if all(w[0].isupper() for w in name_words_pre if w.isalpha()):
                _honorific_lines.append(line)
                continue
        _non_honorific.append(line)
    remaining = _non_honorific   # 称谓行暂存，不进入 Step 6

    # ── Step 6: address ──────────────────────────────────────
    _addr_fragment = re.compile(
        r'\b(Ganjamvari|Wadi|Galli|Nagar|Colony|Layout|Extension|'
        r'Sector|Phase|Block|Wing|Society|Enclave|Apartments?|'
        r'Marg|Chowk|Bazar|Bazaar|Peth|Mohalla|Katra|Chawk|'
        r'Compound|Premises|Estate|Township|Village|Taluk|'
        r'Mandal|District|Dist|Tehsil)\b',
        re.I
    )

    address_lines: list = []
    in_block            = False
    leftover: list      = []

    # ── 第一遍：主地址块收集 ─────────────────────────────────
    for line in remaining:
        if address_hint(line):
            address_lines.append(line)
            in_block = True
        elif in_block and len(line.strip()) < 8:
            address_lines.append(line)
        else:
            if in_block:
                in_block = False
            leftover.append(line)

    # ── 第二遍：捞回孤立地址碎片，并插入正确位置 ───────────────
    rescued_indices: set = set()
    addr_text_so_far = ' '.join(address_lines).lower()

    rescued_fragments: list = []

    for idx, line in enumerate(leftover):
        stripped = line.strip()
        tokens   = stripped.split()

        if _addr_fragment.search(stripped):
            rescued_fragments.append(stripped)
            rescued_indices.add(idx)
            continue

        if (address_lines
                and 1 <= len(tokens) <= 3
                and not re.search(r'[\d@#&]', stripped)
                and stripped.lower() in addr_text_so_far):
            rescued_fragments.append(stripped)
            rescued_indices.add(idx)

    leftover = [l for i, l in enumerate(leftover) if i not in rescued_indices]

    # ── 组装地址字符串（先合并主地址行）────────────────────────
    # 多行地址用 ', ' 连接，单行内保留原有空格
    addr = ', '.join(a.strip().rstrip(',') for a in address_lines)
    addr = re.sub(r'\s*[;]\s*', ', ', addr)
    addr = re.sub(r',\s*,', ',', addr)  # 去除双逗号
    addr = re.sub(r'\s{2,}', ' ', addr)

    _road_word = re.compile(
        r'^(Street|St|Road|Rd|Lane|Ln|Ave|Avenue|Blvd|Marg|'
        r'Path|Wadi|Galli|Chowk|Bazaar?|Mohalla|Nagar|Colony|'
        r'Layout|Sector|Phase|Extension|Enclave|Township)$',
        re.I
    )

    for fragment in rescued_fragments:
        if fragment.lower() in addr.lower():
            continue

        inserted = False
        words = addr.split()
        for wi, word in enumerate(words):
            clean_word = re.sub(r'[^A-Za-z]', '', word)
            if _road_word.match(clean_word):
                words.insert(wi, fragment)
                addr = ' '.join(words)
                inserted = True
                break
        if not inserted:
            addr = addr.rstrip() + ' ' + fragment

    addr = re.sub(r'\s{2,}', ' ', addr)

    if addr.strip():
        result["address"] = addr.strip()

    remaining = leftover

    # 把称谓行还给 remaining，供 Step 7 honorific 提取
    remaining = _honorific_lines + remaining

    # ── Step 7: name ─────────────────────────────────────────
    noise_tokens = re.compile(
        r'^(B@|Email|Tel|Fax|Mobile|Ph|Mr|Ms|Dr|Prof|Inc|Ltd|Pvt|'
        r'Office|Fact|Sales|Marketing|Finance|Operations|'
        r'Dear|From|To|Re|Cc|Note)$',
        re.I)
    common_words = {
        "rice", "paddy", "road", "path", "company", "email",
        "sales", "marketing", "operations", "finance", "office",
        "fact", "export", "import", "spices", "traders",
    }
    # 全小写行里不应包含的常见英语功能词（说明是普通句子而非人名）
    _sentence_function_words = re.compile(
        r'\b(is|are|was|were|not|here|this|that|have|has|had|'
        r'will|would|can|could|should|must|may|might|do|does|did|'
        r'the|and|but|for|with|from|into|onto|upon|about|above|below)\b'
    )

    nlp = spacy.load("en_core_web_sm")

    # ── bbox helpers ────────────────────────────────────────────
    def _bbox_center(bbox):
        xs = [p[0] for p in bbox]
        ys = [p[1] for p in bbox]
        return (min(xs) + max(xs)) / 2, (min(ys) + max(ys)) / 2

    def _bbox_dist(b1, b2):
        cx1, cy1 = _bbox_center(b1)
        cx2, cy2 = _bbox_center(b2)
        return ((cx1 - cx2) ** 2 + (cy1 - cy2) ** 2) ** 0.5

    # ── 姓名格式校验：每个词首字母大写、全大写、或全小写（如低调字体名片）
    def _is_name_case(line: str) -> bool:
        tokens = re.split(r'[\s.\-]+', line.strip())
        words  = [re.sub(r'[^A-Za-z]', '', t) for t in tokens]
        words  = [w for w in words if len(w) >= 2]
        if not words:
            return False
        if all(w.isupper() for w in words):    # 全大写
            return True
        if all(w[0].isupper() for w in words): # 首字母大写
            return True
        # 全小写：部分名片整体使用小写字体（如 'carol soh'）
        # 限制：词数 2-4，纯字母，不含英语功能词
        if all(w.islower() for w in words) and 2 <= len(words) <= 4:
            if not _sentence_function_words.search(' '.join(words)):
                return True
        return False

    # ── basic noise filter ──────────────────────────────────────────
    # 口号/动作词列表，不应被识别为人名（如 BUY SELL TRADE）
    _name_action_re = re.compile(
        r'^(BUY|SELL|TRADE|CALL|VISIT|COME|JOIN|GET|TRY|USE|SEE|FIND|BOOK|'
        r'OPEN|CLOSE|SAVE|SEND|HELP|MAKE|TAKE|GIVE|KEEP|SHOW|TELL|ASK)$', re.I)

    def _is_valid_name(line):
        stripped = line.strip()

        # ★ 命中可配置人名词表，仍需满足大小写格式
        if _name_hints_re and _name_hints_re.search(stripped):
            return _is_name_case(stripped)

        # Reject lines wrapped entirely in brackets/parens
        if re.match(r'^[\(\[].+[\)\]]$', stripped):
            return False

        # Reject short all-caps acronyms (1-5 chars, all uppercase letters only)
        if re.match(r'^[A-Z]{1,5}$', stripped):
            return False

        # Reject slogan/action lines: all tokens are action verbs (BUY SELL TRADE)
        _toks = [t for t in re.split(r'\s+', stripped.strip()) if t]
        if len(_toks) >= 2 and all(_name_action_re.match(t) for t in _toks):
            return False

        # 头衔前缀（Dr/Mr/Ms/Prof）+ 人名格式 -> 直接通过，避免 'Dr' 被 address_hint 误判为 Drive
        _honorific_re = re.compile(
            r'^(Dr\.?|Mr\.?|Mrs\.?|Ms\.?|Prof\.?|Rev\.?|Sir)\s+'
            r'([A-Z][A-Za-z]+(?:\s+[A-Z][A-Za-z]+)+)$', re.I)
        if _honorific_re.match(stripped):
            return True

        # 人名通常由 >= 2 个词组成（姓名）；单个词不认为是人名
        name_word_count = len(stripped.split())
        if name_word_count < 2:
            return False
        # 以 'THE' 开头的通常是品牌/公司名，不是人名
        if re.match(r'^the\b', stripped, re.I):
            return False
        # 含星期/营业时间词（如 'Lunch Tue. Fri.'）-> 不是人名
        _days_re = re.compile(
            r'\b(Mon|Tue|Wed|Thu|Fri|Sat|Sun|'
            r'Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday|'
            r'Lunch|Dinner|Breakfast|Brunch|Hours|Open|Closed|Daily|Weekly)\b', re.I)
        if _days_re.search(stripped):
            return False
        return (
            len(stripped) > 1
            and not re.search(r'[\d@]', stripped)
            and not noise_tokens.match(stripped)
            and not address_hint(stripped)
            and stripped.lower() not in common_words
            and _is_name_case(stripped)
        )

    # ── NLP name validator ─────────────────────────────────────────────
    def _looks_like_name(line):
        doc     = nlp(line)
        persons = [ent.text for ent in doc.ents if ent.label_ == 'PERSON']

        # NER 命中 PERSON -> 强置信，直接 True
        if persons:
            return True

        content_tokens = [
            tok for tok in doc
            if not tok.is_stop and not tok.is_punct and not tok.is_space
        ]
        if not content_tokens:
            return False

        # POS 过滤：仅在明确是非名字词性时才否定
        # 注意：NOUN 不纳入否定，因为很多英文人名同时是普通名词
        # （Mark/Grace/Hunter/Dean/Stone 等），会造成大量误杀。
        # 只过滤 VERB/ADV/NUM 这些几乎不可能是人名的词性。
        hard_bad_pos = {'VERB', 'ADV', 'NUM'}
        if all(tok.pos_ in hard_bad_pos for tok in content_tokens):
            # 所有实质 token 都是强否定词性 -> 肯定不是名字
            return False

        # 其余情况（含 NOUN/ADJ/PROPN 混合）-> 交给 Pass 2 放宽判断
        return None

    # ── spaCy PERSON extractor ──────────────────────────────────────
    def _spacy_person(text):
        doc     = nlp(text)
        persons = [ent.text for ent in doc.ents if ent.label_ == "PERSON"]
        if not persons:
            return None
        candidate = persons[0].split("\n")[0].strip()
        return candidate if _is_valid_name(candidate) else None

    # ── build candidate list with bbox ───────────────────────────────────
    tagged_remaining = []
    for line in remaining:
        bbox = None
        if tagged_lines:
            for (t, b) in tagged_lines:
                if fix_ocr_text([t])[0] == line:
                    bbox = b
                    break
        # 若 bbox 未找到，检查该行是否是从混合行拆分出的 name_part
        if bbox is None and line in _split_bbox_map:
            bbox = _split_bbox_map[line]
        tagged_remaining.append((line, bbox))

    # Sort nearest-to-title first; keep original order if no title_bbox
    if title_bbox is not None:
        tagged_remaining.sort(
            key=lambda item: _bbox_dist(item[1], title_bbox)
            if item[1] is not None else float("inf")
        )

    # ── iterate candidates, validate with NLP ────────────────────────────────
    addr_words: set = set()
    if result["address"]:
        addr_words = {w.lower() for w in result["address"].split()}

    def _try_extract(require_ner: bool):
        for line, _bbox in tagged_remaining:
            if not _is_valid_name(line):
                continue
            # 显式排除 bullet 分隔的城市列表行（如 'Gent * Boston * Hong Kong'）
            if len(re.findall(r'[\*•·\|]', line)) >= 2:
                continue

            # ★ 词表命中的行：跳过地址词过滤和 NLP，直接返回
            if _name_hints_re and _name_hints_re.search(line.strip()):
                return line.strip() if _is_name_case(line.strip()) else None

            line_words = {w.lower() for w in line.strip().split()}
            if line_words and line_words.issubset(addr_words):
                continue

            is_all_caps  = bool(re.match(r'^[A-Z][A-Z\s\.\-]+$', line.strip()))
            is_all_lower = bool(re.match(r'^[a-z][a-z\s\.\-]+$', line.strip()))
            # 全大写或全小写都转成 title case 传给 NLP，提高 NER 识别率
            check_line   = line.title() if (is_all_caps or is_all_lower) else line

            # 头衔前缀（Dr/Mr/Ms/Prof）直接确认为人名，跳过 NLP
            _honorific_chk = re.compile(
                r'^(Dr\.?|Mr\.?|Mrs\.?|Ms\.?|Prof\.?|Rev\.?|Sir)\s+'
                r'([A-Z][A-Za-z]+(?:\s+[A-Z][A-Za-z]+)+)$', re.I)
            if _honorific_chk.match(line.strip()):
                # 全大写头衔行 -> title case（DR KELLY FOCHT -> Dr Kelly Focht）
                return line.strip().title() if is_all_caps else line.strip()

            verdict = _looks_like_name(check_line)

            if verdict is False:
                continue

            if verdict is True:
                candidate = _spacy_person(check_line)
                cleaned_line = re.sub(r'[;:,\.]+$', '', line.strip())
                if candidate:
                    cand = re.sub(r'[;:,\.]+$', '', candidate.strip())
                    if is_all_caps:  return cand.upper()
                    if is_all_lower: return cand.title()
                    return cand
                # NER 没有返回，但 NLP 置信，直接使用原行（格式化）
                if is_all_caps:  return cleaned_line.upper()
                if is_all_lower: return cleaned_line.title()
                return cleaned_line

            if not require_ner and len(line.strip().split()) <= 4:
                cleaned = re.sub(r'[;:,\.]+$', '', line.strip())
                if is_all_lower: return cleaned.title()
                return cleaned

        return None

    # ── 称谓行优先识别：'DR KELLY FOCHT' / 'Mr. John Smith' ────────────
    # 在普通 NLP 流程之前，先提取明确带称谓的姓名行，
    # 避免被 address_hint(Dr=Drive) 或 noise_tokens(Dr) 误杀
    _honorific_re = re.compile(
        r'^(Dr\.?|Mr\.?|Mrs\.?|Ms\.?|Prof\.?|Rev\.?|Sir|'
        r'Capt\.|Col\.|Gen\.|Lt\.|'
        r'Dipl[\.\-](?:Ing|Kfm|Vw|Inf|Math|Phys|Chem|Bio|Jur|Psych)\.?|'
        r'Ing\.|Mag\.|BSc\.|MSc\.|MBA\.|PhD\.)\s*[:\.]?\s*'
        r'([A-Z][A-Za-z]+(?:\s+[A-Z][A-Za-z]+){1,2})',
        re.I
    )
    if not result["name"]:
        for idx_hon, (line, _bbox) in enumerate(tagged_remaining):
            m_hon = _honorific_re.match(line.strip())
            if m_hon:
                name_words = m_hon.group(2).strip().split()
                if all(w[0].isupper() for w in name_words if w.isalpha()):
                    hon = m_hon.group(1).rstrip('.')
                    hon = hon[0].upper() + hon[1:].lower()  # 标准化: DR -> Dr
                    name_str = m_hon.group(2).strip()
                    # 去掉尾部学位后缀（PhD/MD/MBA等），这些被贪婪地吸入了 group(2)
                    _degree_sfx = re.compile(
                        r'\s+(?:PhD|MD|MBA|MSc|BSc|BA|MA|JD|DDS|DVM|DO|RN|CPA|'
                        r'MBChB|MBBS|FRCS|MRCP|MPH|MS|BS|BE|BTech|MTech)\.?$', re.I)
                    name_str = _degree_sfx.sub('', name_str).strip()
                    # 去掉尾部地名/街道词（如 'Einsteinufer' 来自合并行末尾的地址）
                    # 限制名字最多 3 个词，并剥去以街道词结尾的多余词
                    _street_sfx = re.compile(
                        r'(ufer|strasse?|allee|weg|platz|gasse|ring|damm|chaussee)$'
                        r'|\b(avenue|street|road|lane|blvd|boulevard|drive|court|place|way)\b',
                        re.I)
                    _name_words = name_str.split()
                    while len(_name_words) > 2 and _street_sfx.search(_name_words[-1]):
                        _name_words.pop()
                    name_str = ' '.join(_name_words[:3])  # 最多取前 3 词
                    if name_str.isupper():
                        name_str = name_str.title()
                    # 学术学位前缀（Dipl-Ing/MSc/BSc等）不作为称谓前缀显示
                    _is_degree = bool(re.match(
                        r'^(Dipl|BSc|MSc|MBA|PhD|Ing|Mag)\.?', hon, re.I))
                    result["name"] = name_str if _is_degree else hon + '. ' + name_str
                    # 从候选列表移除，防止 _try_extract 覆盖
                    tagged_remaining.pop(idx_hon)
                    break

    # Pass 1: NER must confirm PERSON
    result["name"] = result["name"] or _try_extract(require_ner=True)

    # Pass 2: relaxed fallback if nothing found
    if not result["name"]:
        result["name"] = _try_extract(require_ner=False)

    # ── Step 8a: company proximity merge ─────────────────
    # 若已识别出 company，检查所有未被消费的 tagged_lines，
    # 若某行 bbox 与 company_bbox 的距离明显小于它与其他所有行的距离
    # （即该行在空间上孤立地靠近 company），则按 y 坐标顺序合并到 company。
    # 判定标准：
    #   near_dist  = 与 company_bbox 的距离
    #   other_min  = 与其他所有已识别字段 bbox 的最小距离
    #   命中条件：near_dist < proximity_threshold
    #             AND near_dist < other_min * isolation_ratio
    if result["company"] and company_bbox and tagged_lines:
        proximity_threshold = 120   # 像素，可调
        isolation_ratio     = 0.5   # near_dist < other_min * ratio 才算孤立

        # 收集已识别字段对应的 bbox（用于计算 other_min）
        used_texts = set()
        for fld in ("name", "job_title", "address"):
            if result.get(fld):
                used_texts.add(result[fld])
        for fld in ("email", "phone", "website"):
            for v in (result.get(fld) or []):
                used_texts.add(v)
        # company 本身加入（原始大小写 + 整体字符串），防止自身被 merge
        used_texts.add(result["company"])
        for seg in result["company"].split():
            used_texts.add(seg)        # 原始大小写
            used_texts.add(seg.lower()) # 小写备用

        used_bboxes = [
            b for (t, b) in tagged_lines
            if b and (t.strip() in used_texts
                      or any(t.strip().lower() in u.lower() for u in used_texts))
        ]

        # 候选：未被消费的行（非空、有 bbox、不是地址子串、不含标签关键词）
        addr_str = result.get('address') or ''
        candidates = [
            (t, b) for (t, b) in tagged_lines
            if b and t.strip()
            and t.strip() not in used_texts
            and t.strip().lower() not in used_texts
            and not (addr_str and t.strip() in addr_str)
            and not _label_split.search(fix_ocr_text([t.strip()])[0])  # 含标签行已被Step0消费
            # 排除包含已识别 name+title 的原始合并行（如 'Bernard Desarnauts Founder & CEO'）
            and not (result.get('name') and result.get('job_title')
                     and result['name'] in t and result['job_title'] in t)
            and not (result.get('name') and result['name'] in t
                     and t.strip() != result['name'])  # name 的超集行
        ]

        nearby = []
        for text, bbox in candidates:
            near_dist = _bbox_dist(bbox, company_bbox)
            if near_dist > proximity_threshold:
                continue
            # 隔离检查：若该行与某个已用字段的距离 < near_dist * isolation_ratio
            # 说明它更靠近别的字段，不应并入 company
            other_bboxes = [b for (t, b) in tagged_lines
                            if b and b is not company_bbox
                            and t.strip() in used_texts]
            if other_bboxes:
                other_min = min(_bbox_dist(bbox, ub) for ub in other_bboxes)
                if other_min < near_dist * isolation_ratio:
                    continue
            # 排除已经是 company 子串的行（防止重复）
            if result["company"] and text.strip().lower() in result["company"].lower():
                continue
            nearby.append((text, bbox))

        if nearby:
            # 按 bbox 中心 y 坐标排序，与 company_bbox 组合后按顺序合并
            def _cy(bbox):
                ys = [p[1] for p in bbox]
                return (min(ys) + max(ys)) / 2
            company_cy = _cy(company_bbox)
            # 将 company 本身也加入排序
            all_parts = [(result["company"], company_cy)]
            for text, bbox in nearby:
                all_parts.append((text.strip(), _cy(bbox)))
            all_parts.sort(key=lambda x: x[1])
            # 去重：避免 tagged_lines 里同一行被重复合并
            seen_parts = set()
            deduped_parts = []
            for part_text, part_cy in all_parts:
                norm = part_text.strip().lower()
                if norm not in seen_parts:
                    seen_parts.add(norm)
                    deduped_parts.append((part_text, part_cy))
            result["company"] = " ".join(p[0] for p in deduped_parts)

    # ── Step 8: largest-bbox fallback ────────────────────
    # 若 name 或 company 仍未识别，从 tagged_lines 中找面积最大的
    # text box，将其文本填入对应字段。
    # 面积 = bbox 的宽 × 高（近似为外接矩形面积）。
    # 已被其他字段消费的行不参与（通过检查 remaining_texts 排除）。
    if (not result["name"] or not result["company"]) and tagged_lines:
        def _bbox_area(bbox):
            xs = [p[0] for p in bbox]
            ys = [p[1] for p in bbox]
            return (max(xs) - min(xs)) * (max(ys) - min(ys))

        # 按面积降序排列所有 tagged_lines
        sorted_by_area = sorted(
            tagged_lines,
            key=lambda tb: _bbox_area(tb[1]) if tb[1] else 0,
            reverse=True
        )

        # 分别收集 name 和 company 候选，按偏好排序
        _fallback_candidates = []
        for text, bbox in sorted_by_area:
            if not text.strip(): continue
            # fix_ocr_text 后再和已消费字段比较（tagged_lines 存原始文本）
            text_fixed = fix_ocr_text([text.strip()])[0]
            already_used = (
                text_fixed in (result["email"] or [])
                or text_fixed in (result["phone"] or [])
                or text_fixed in (result["website"] or [])
                or text_fixed == result.get("job_title")
                or text_fixed == result.get("address")
                # 地址子串也排除（如 'Buffalo, NY 98052' 是 address 的一部分）
                or (result.get("address") and text_fixed in result["address"])
                or text.strip() == result.get("name")
                or text.strip() == result.get("company")
                # 称谓行：text 的 title case 或原始形式包含 result['name'] 的核心部分
                or (result.get("name") and (
                    result["name"].lower() in text_fixed.lower()
                    or text_fixed.title() == result.get("name")
                    or any(part.lower() in text_fixed.lower()
                           for part in result["name"].split()
                           if len(part) > 2)
                ))
                or bool(_label_split.search(text_fixed))  # 含标签行不做 fallback
            )
            # 显式排除 bullet 分隔的装饰行
            is_bullet_footer = len(re.findall(r'[\*•·\|]', text.strip())) >= 2
            if not already_used and not is_bullet_footer:
                _fallback_candidates.append(text.strip())

        def _score_name(t):
            # 低分 = 更适合做 name
            # 全大写2词 -> 可能是公司，优先级低
            toks = t.split()
            is_all_caps = all(w.isupper() for w in toks if w.isalpha())
            has_apostrophe = "'" in t or "\u2019" in t
            return (is_all_caps, has_apostrophe, -len(t))

        if not result["name"]:
            # 优先选混合大小写（更像人名），其次全大写
            name_cands = sorted(_fallback_candidates, key=_score_name)
            for cand in name_cands:
                if _is_valid_name(cand):
                    result["name"] = cand
                    _fallback_candidates.remove(cand)
                    break
        if not result["company"]:
            _addr_words_fb = re.compile(
                r'\b(Street|St|Road|Rd|Ave|Avenue|Lane|Blvd|Drive|Building|Bldg|'
                r'Floor|Suite|Ste|Apt|Main|Miramar|Park|Plaza|Tower)\b', re.I)
            for cand in _fallback_candidates:
                # 跳过：含货币、长句词、地址词、以数字开头的行
                if re.search(r'[\$\£\€\¥]|\bplease\b|\bprior\b|\bavoid\b|\bcancel\b|'
                             r'\bappointment\b|\bnotice\b|\bfee\b', cand, re.I):
                    continue
                if re.match(r'^\d', cand):           # 以数字开头（地址门牌）
                    continue
                if _addr_words_fb.search(cand):       # 含地址关键词
                    continue
                if address_hint(cand) or re.search(r'\d', cand):  # 含地址特征或数字
                    continue
                # 以常见英语句首词开头 -> 普通句子，不是公司名
                if re.match(r'^(Your|The\s|A\s|An\s|To\s|We\s|Our\s|This\s|That\s|'
                             r'Please\s|It\s|If\s|In\s|For\s|All\s|By\s|At\s|Specializing\s)', cand, re.I):
                    continue
                # 长宣传语（>40字符且含常见介词/连词）-> 不是公司名
                if (len(cand) > 40
                        and re.search(r'\b(and|for|to|of|with|at|by|the|in)\b', cand)):
                    continue
                if is_company_line(cand) or len(cand.split()) <= 6:
                    result["company"] = cand
                    break

        # 最终兜底：如果 company 仍为空，尝试从 website 域名提取主域名作为公司名
        # 仅当域名不含 www（说明是直接写公司.com 的形式，如 'HUMMINGBIRD.COM'）
        if not result["company"] and result["website"]:
            for url in result["website"]:
                cleaned = re.sub(r'^www\.', '', url, flags=re.I)
                parts = cleaned.split('.')
                if parts and len(parts) == 2:  # 恰好 '主域名.TLD'，不是 www.x.com 形式
                    main_domain = parts[0]
                    if len(main_domain) >= 3:
                        result["company"] = main_domain.upper() if main_domain.isupper() else main_domain
                        break

    return result


# ─────────────────────────────────────────────────────────────
# 5. Main Pipeline
# ─────────────────────────────────────────────────────────────

def process_business_card(image_path: str, name_hints: list = None, company_hints: list = None, reader=None):
    """
    End-to-end pipeline:
        OCR -> row-merge -> annotated image -> structured JSON

    name_hints : list of str, optional
        可配置人名词表，透传给 classify_card_info。
        示例：['Manan', 'Rahul', 'Priya']

    company_hints : list of str, optional
        可配置公司名词表，透传给 classify_card_info。
        示例：['Venkatesh', 'SIXONIC']

    reader : easyocr.Reader, optional
        预先初始化好的 Reader 实例。传入时直接复用，不再重新加载模型（Web 服务推荐）。
        不传时函数内部自动创建（兼容命令行单次调用）。
    """
    image_path = str(image_path)

    print(f"\n[1/3] EasyOCR (CRAFT detector) -> {image_path}")
    if reader is None:
        reader = easyocr.Reader(['en'], gpu=True)
    results = reader.readtext(image_path)
    print(f"    {len(results)} text regions detected (raw)")

    results = merge_ocr_results(results)
    print(f"    {len(results)} lines after row-merging")

    print("[2/3] Drawing bounding boxes ...")
    annotated_path = draw_ocr_boxes(image_path, results)

    sorted_results = sorted(results, key=lambda r: r[0][0][1])
    lines = [text.strip() for (_, text, _) in sorted_results if text.strip()]

    tagged_lines = [
        (text.strip(), bbox)
        for (bbox, text, _) in sorted_results
        if text.strip()
    ]

    # ── logo / repeated-token dedup ──────────────────────────
    # OCR 经常把 logo 里的文字和正文都识别出来，导致 token 重复。
    # 例：正文 'Gold Circle partner of Thomas cook' 已包含了 logo 行
    # 'Thomas' 和 'Cook' 的所有 token，后者可安全丢弃。
    # 规则：若某行的所有 token（≥2字符，忽略大小写）都已出现在
    # 其他某一行的 token 集合中，则将该行视为子集行并过滤掉。
    def _dedup_subset_lines(line_list):
        def tokens(l):
            return {t.lower() for t in re.split(r'[\s,;.@]+', l) if len(t) >= 2}
        def _is_data_line(l):
            # email / URL 行不能作为超集，否则会误删人名、公司名
            return bool(re.search(r'@|www\.|https?://', l, re.I))
        token_sets = [tokens(l) for l in line_list]
        keep = []
        for i, line in enumerate(line_list):
            ts = token_sets[i]
            if not ts:
                keep.append(i)
                continue
            dominated = any(
                i != j
                and ts.issubset(token_sets[j])
                and not _is_data_line(line_list[j])
                for j in range(len(line_list))
            )
            if not dominated:
                keep.append(i)
        return [line_list[i] for i in keep]

    lines = _dedup_subset_lines(lines)
    # fix_ocr_text 可能改变文本（如 wWWinternauts.io -> www.internauts.io），
    # 过滤前先对 tagged_lines 的文本做同样修正，确保与 lines 匹配
    tagged_lines = [(fix_ocr_text([t])[0], b) for (t, b) in tagged_lines]
    tagged_lines = [(t, b) for (t, b) in tagged_lines if t in lines]

    print(f"\nRaw OCR lines:\n  " + "\n  ".join(lines))

    print("\n[3/3] Classifying card information ...")
    info = classify_card_info(lines, tagged_lines, name_hints=name_hints, company_hints=company_hints)

    print("\nStructured JSON:")
    print(json.dumps(info, ensure_ascii=False, indent=2))

    json_path = Path(image_path).stem + "_result.json"
    with open(json_path, "w", encoding="utf-8") as f:
        json.dump(info, f, ensure_ascii=False, indent=2)

    print(f"\nFiles generated:")
    print(f"  * Annotated image : {annotated_path}")
    print(f"  * JSON result     : {json_path}")

    return info, annotated_path


# ─────────────────────────────────────────────────────────────
if __name__ == "__main__":
    image_file = sys.argv[1] if len(sys.argv) > 1 else "business_card.jpg"
    if not Path(image_file).exists():
        print(f"[ERROR] File not found: {image_file}")
        sys.exit(1)

    # name_hints 可从命令行第二个参数传入（逗号分隔），例如：
    #   python business_card_ocr.py card.jpg "Manan,Rahul,Priya"

    name_hints = ['Shrikanth', 'ANILBHAI', 'Babasaheb', 'Harde']
    company_hints = ['SWASTIK CARE']

    process_business_card(image_file, name_hints=name_hints, company_hints=company_hints)


