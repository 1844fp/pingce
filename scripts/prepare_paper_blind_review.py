"""Make two independent, counterbalanced, unscored locally held review packages."""
import csv
import json
from pathlib import Path
import secrets
from xml.etree import ElementTree as ET
from zipfile import ZipFile

from scripts.writing_pilot_review import digest

ROOT = Path(__file__).resolve().parents[1]
BASE = Path('E:/AI/codex/agent-team/deliveries/bilibili-20261126')
W = '{http://schemas.openxmlformats.org/wordprocessingml/2006/main}'
M = '{http://schemas.openxmlformats.org/officeDocument/2006/math}'
RUBRIC = [
    ('研究设计', '问题、基准日、主体和权利边界是否清楚'),
    ('证据与引用', '抽核至少三项关键主张，记录原文页表和正式条目，指出找不到的引用'),
    ('数字与口径', '复算至少一行估值及一个阈值，核对币种、单位、年度和折现口径'),
    ('推论边界', '模型假设与公司事实是否区分，结论是否超出证据'),
    ('审阅可用性', '章节衔接、表注、重复论述和复现资料是否妨碍独立读者理解'),
]


def visible(node):
    return ''.join(t.text or '' for t in node.iter() if t.tag in (W+'t', M+'t')).strip()


def extract(file):
    with ZipFile(file) as archive:
        body = ET.fromstring(archive.read('word/document.xml')).find(W+'body')
    blocks = []
    paragraphs = tables = rows = 0
    for node in body:
        if node.tag == W+'p' and visible(node):
            paragraphs += 1
            blocks.append(f'P{paragraphs:03d}  {visible(node)}')
        elif node.tag == W+'tbl':
            tables += 1
            for i, row in enumerate(node.findall(W+'tr'), 1):
                rows += 1
                cells = [visible(cell).replace('|', '｜') for cell in row.findall(W+'tc')]
                blocks.append(f'T{tables:02d}行{i:02d}  ' + ' | '.join(cells))
    return '\n\n'.join(blocks)+'\n', dict(paragraphs=paragraphs, tables=tables, rows=rows)


def main():
    project = ROOT/'reports'/('盲审材料-'+secrets.token_hex(4))
    private = project/'仅协调人'
    private.mkdir(parents=True)
    papers = [BASE/'A/A_定稿正文.docx', BASE/'delivery/B_正文稿.docx']
    secrets.SystemRandom().shuffle(papers)
    mapping = []
    for reviewer in (1,2):
        pack = project/f'评审员{reviewer}'
        pack.mkdir()
        form = []
        for order, paper in enumerate(papers if reviewer==1 else reversed(papers),1):
            code = secrets.token_hex(4).upper()
            out = pack/f'{order}-{code}.txt'
            content, counts = extract(paper)
            out.write_text(content,encoding='utf-8-sig')
            assert out.read_text(encoding='utf-8-sig') == content
            mapping.append(dict(reviewer=reviewer,code=code,source=str(paper),source_sha256=digest(paper),
                                copy_sha256=digest(out),**counts))
            form.extend([[code,aspect,question,'','','','',''] for aspect,question in RUBRIC])
        with (pack/'独立评审表.csv').open('w',newline='',encoding='utf-8-sig') as handle:
            writer=csv.writer(handle)
            writer.writerow(['匿名稿号','维度','核对内容','判定','稿件段号或表行','原始依据及页表','理由与建议','严重问题'])
            writer.writerows(form)
        (pack/'阅读说明.md').write_text("""# 论文独立评审

请依文件名前缀顺序独立审阅两篇，完成后将本目录的评审表交协调人。每项判定填写“满足”“部分满足”“不满足”或“材料不足”。每项至少给一处可复核的 P 段号或 T 表格行号。严重问题填“有”或“无”并在理由中说明；材料未提供时可填“待核”。不得把材料不足直接记为错误，保留修订前表单。

核验资料位于本机 E:/AI/codex/agent-team/deliveries/bilibili-20261126/case。financial-facts.csv 可定位财报数字，scenario-inputs.json 为参数，valuation-results.json、sensitivity.json 和 reverse-thresholds.json 用于独立复算后的对照，evidence-locations.json 提供原始定位。复核文献时记录文题、页表与主张；模型或前序审稿意见不能替代原文。

匿名文本保留正文、表格文字和文内参考条目。图片、图内文字、数学版式、脚注和分页可能缺失，不在这份材料上评价版式。若信息仅见图、注或公式，请填写“材料不足”，请协调人提供去标识的对应页。本轮只检验最终稿质量，流程与模型身份不参与判断。
""",encoding='utf-8')
    (private/'解盲映射.json').write_text(json.dumps(mapping,ensure_ascii=False,indent=2),encoding='utf-8')
    (private/'收回规则.md').write_text('只分发各人专属目录。两份答卷锁定并记录摘要后再解盲。按源稿及维度对齐，报告原始一致数/共同可评数，另列缺失与材料不足。分歧由第三方按原文仲裁。当前实收评审表 0，评分及一致率均待测。',encoding='utf-8')
    print(project)


if __name__=='__main__':
    main()
