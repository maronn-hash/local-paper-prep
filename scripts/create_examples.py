"""Generate original, fictional fixtures. Not research findings or investment data."""
from pathlib import Path
from reportlab.pdfgen import canvas
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.platypus import Table, TableStyle
from reportlab.lib import colors

ROOT = Path(__file__).resolve().parents[1]
FONT = "Helvetica"
for font_path in [Path('/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'), Path('C:/Windows/Fonts/arial.ttf')]:
    if font_path.is_file():
        pdfmetrics.registerFont(TTFont('ExampleSans', str(font_path)))
        FONT = 'ExampleSans'
        break

def lines(c, values, x=55, y=730, font=None, size=11):
    font = font or FONT
    c.setFont(font, size)
    for value in values:
        c.drawString(x, y, value)
        y -= 22

def create():
    papers = ROOT / "examples/papers"
    earnings = ROOT / "examples/earnings"
    papers.mkdir(parents=True, exist_ok=True)
    earnings.mkdir(parents=True, exist_ok=True)
    c = canvas.Canvas(str(papers / "english_paper.pdf"))
    c.setTitle("Fictional RAG study - preprocessing example")
    lines(c, ["A Small Study of Retrieval Quality", "FICTIONAL SAMPLE - NOT A REAL RESEARCH PAPER"], size=14)
    lines(c, ["Abstract", "This sample describes a fictional retrieval experiment.",
              "We compare lexical retrieval with a hybrid retrieval method.",
              "The evaluation uses 100 synthetic questions and a fixed document collection.",
              "The reported numbers are examples for testing PDF extraction only.",
              "They must not be presented as verified scientific findings."], y=650)
    c.showPage()
    lines(c, ["Methods and limitations", "Lexical retrieval found relevant evidence for 65 of 100 questions.",
              "Hybrid retrieval found relevant evidence for 78 of 100 questions.",
              "These fictional values do not establish statistical significance.",
              "Limitations include the small synthetic dataset and no external validation.",
              "A real evaluation should inspect source passages and measure latency.",
              "Preserve the original evidence and PDF page numbers when translating."], y=730)
    c.save()

    pdfmetrics.registerFont(UnicodeCIDFont("HeiseiMin-W3"))
    c = canvas.Canvas(str(earnings / "bilingual_earnings.pdf"))
    c.setTitle("Fictional bilingual earnings - preprocessing example")
    lines(c, ["Example Company - Quarterly Results", "FICTIONAL SAMPLE - NOT AN ACTUAL COMPANY DISCLOSURE"], size=13)
    lines(c, ["Period: Q2 FY2026 (quarter only, not year-to-date)",
              "Unit: JPY million. Figures below are illustrative.",
              "Revenue increased due to higher subscription sales.",
              "The full-year forecast remains unchanged."], y=650)
    table = Table([["Metric", "Q2 FY2025", "Q2 FY2026"], ["Revenue", "1,200", "1,380"],
                   ["Operating profit", "120", "145"], ["Net income", "80", "96"]], colWidths=[190, 120, 120], rowHeights=32)
    table.setStyle(TableStyle([("GRID", (0,0),(-1,-1),0.6,colors.grey),
                               ("BACKGROUND", (0,0),(-1,0),colors.HexColor("#eae3f4")),
                               ("FONTNAME", (0,0),(-1,-1),FONT),
                               ("VALIGN", (0,0),(-1,-1),"MIDDLE")]))
    table.wrapOn(c, 450, 150)
    table.drawOn(c, 55, 410)
    c.showPage()
    lines(c, ["日本語補足：この資料は動作確認用の架空データです。",
              "対象期間は四半期単独です。累計の数値ではありません。",
              "表の金額単位は百万円です。億円に読み替えないでください。",
              "売上高の増加要因はサブスクリプション販売の増加です。",
              "通期予想は変更していません。配当については記載がありません。",
              "翻訳や要約の結果ではなく、抽出前の原文サンプルです。"], font="HeiseiMin-W3")
    c.save()

if __name__ == "__main__":
    create()
