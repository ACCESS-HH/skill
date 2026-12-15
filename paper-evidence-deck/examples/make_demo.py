"""Create a synthetic ThermoGate paper/template/starting-deck demo case.

Usage:
    python3 -X utf8 examples/make_demo.py <output-dir>

The output is written under <output-dir>/inputs; <output-dir>/deck_plan.json is
an illustrative plan for the generated case.  This case is entirely synthetic
and is NOT an official Playground case.  It requires PyMuPDF, python-pptx,
matplotlib and numpy (optional demo dependencies).
"""
import json
import math
import sys
from pathlib import Path

import fitz
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
from pptx import Presentation
from pptx.util import Inches, Pt

BASE = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else Path(__file__).resolve().parent / "demo_run"
OUT = BASE / "inputs"
OUT.mkdir(parents=True, exist_ok=True)

# ---------------------------------------------------------------------------
# A small raster result figure
# ---------------------------------------------------------------------------
labels = ["Baseline", "ThermoGate"]
latency = [82.0, 62.8]
fig, ax = plt.subplots(figsize=(6.2, 3.6), dpi=180)
bars = ax.bar(labels, latency, color=["#6b7280", "#0f766e"], width=0.55)
ax.set_ylabel("P95 latency (ms)")
ax.set_ylim(0, 95)
for b, v in zip(bars, latency):
    ax.text(b.get_x() + b.get_width() / 2, v + 2, f"{v:.1f} ms", ha="center", va="bottom", fontsize=11)
ax.set_title("P95 latency under sustained load", fontsize=12)
ax.spines[["top", "right"]].set_visible(False)
fig.tight_layout()
img_path = OUT / "fig2_latency.png"
fig.savefig(img_path)
plt.close(fig)

# ---------------------------------------------------------------------------
# PDF paper
# ---------------------------------------------------------------------------
pdf_path = OUT / "paper.pdf"
doc = fitz.open()
W, H = 595, 842


def textbox(page, rect, text, size=10.5, fontname="helv", color=(0, 0, 0), align=0):
    page.insert_textbox(fitz.Rect(*rect), text, fontsize=size, fontname=fontname, color=color, align=align)


def heading(page, y, text, size=15):
    page.insert_text((50, y), text, fontsize=size, fontname="hebo", color=(0.05, 0.16, 0.29))


# --- Page 1: title / abstract / introduction + vector Figure 1 ---
p = doc.new_page(width=W, height=H)
p.insert_text((50, 68), "ThermoGate: Thermal-Aware Scheduling for Edge Inference", fontsize=20, fontname="hebo")
p.insert_text((50, 90), "A. Researcher, B. Coauthor  |  Example Lab  |  Demo Paper 2026", fontsize=10, fontname="helv", color=(0.25, 0.25, 0.25))
heading(p, 130, "Abstract", 14)
textbox(p, (50, 140, 540, 220), (
    "Edge inference latency spikes when device temperature rises. We study whether a lightweight "
    "thermal-aware scheduler can reduce tail latency without sacrificing accuracy. ThermoGate combines "
    "a per-core thermal predictor with a threshold-based admission controller. On three edge devices it "
    "reduces p95 latency by 23.4% relative to the baseline (82.0 ms to 62.8 ms) while maintaining 99.2% accuracy. "
    "We evaluate only three devices and do not measure outdoor environments."
), size=10.2)
heading(p, 255, "1 Introduction", 14)
textbox(p, (50, 265, 540, 340), (
    "Real-time perception on edge devices must meet strict tail-latency targets. Prior work schedules work by "
    "utilization, but ignores thermal state. This paper asks: can thermal-aware admission control prevent latency "
    "spikes without sacrificing accuracy? We introduce ThermoGate, a two-stage scheduler with a 4 ms control interval. "
    "Our contribution is an empirical evaluation of thermal feedback on three edge platforms."
), size=10.2)
# Vector schematic
p.draw_rect(fitz.Rect(70, 385, 210, 475), color=(0.05, 0.25, 0.45), fill=(0.90, 0.95, 0.99), width=1.2)
p.insert_text((85, 418), "Thermal\npredictor", fontsize=11, fontname="hebo")
p.draw_rect(fitz.Rect(250, 385, 390, 475), color=(0.05, 0.25, 0.45), fill=(0.90, 0.95, 0.99), width=1.2)
p.insert_text((265, 418), "Admission\ncontroller", fontsize=11, fontname="hebo")
p.draw_rect(fitz.Rect(420, 385, 540, 475), color=(0.05, 0.25, 0.45), fill=(0.90, 0.95, 0.99), width=1.2)
p.insert_text((435, 418), "Edge\nruntime", fontsize=11, fontname="hebo")
p.draw_line((210, 430), (250, 430), color=(0.05, 0.25, 0.45), width=1.5)
p.draw_line((390, 430), (420, 430), color=(0.05, 0.25, 0.45), width=1.5)
textbox(p, (50, 490, 545, 545), "Figure 1: ThermoGate system overview. The thermal predictor feeds an admission controller that throttles non-critical work before the edge runtime.", size=9.2, fontname="helv", color=(0.25, 0.25, 0.25))
p.insert_text((W / 2 - 8, 825), "1", fontsize=9, fontname="helv")

# --- Page 2: raster Figure 2 and Results ---
p = doc.new_page(width=W, height=H)
heading(p, 52, "2 Method", 15)
textbox(p, (50, 62, 545, 150), (
    "ThermoGate samples per-core temperature every 4 ms. When the predicted temperature exceeds 78 C, the admission "
    "controller delays low-priority inference requests by at most 8 ms. The scheduler keeps a queue of high-priority "
    "requests and records the observed latency. We compare against a utilization-only baseline on three devices."
), size=10.2)
heading(p, 170, "3 Results", 15)
textbox(p, (50, 180, 545, 238), (
    "Under sustained load, ThermoGate reduces P95 latency from 82.0 ms to 62.8 ms, a relative reduction of 23.4% "
    "and an absolute reduction of 19.2 ms (Fig. 2). Mean accuracy is 99.2%, compared with 99.1% for the baseline. "
    "Energy per request decreases from 5.1 W to 4.8 W."
), size=10.2)
# Insert raster image
p.insert_image(fitz.Rect(88, 260, 510, 515), filename=str(img_path))
textbox(p, (50, 535, 545, 590), "Figure 2: P95 inference latency under sustained load. Baseline reaches 82.0 ms; ThermoGate reaches 62.8 ms. Lower is better.", size=9.2, fontname="helv", color=(0.25, 0.25, 0.25))
textbox(p, (50, 610, 545, 690), (
    "We next examine whether the latency reduction is robust across thermal conditions. The improvement is "
    "consistent across the three tested devices. However, the accuracy difference is small and the experiments "
    "do not isolate the contribution of the admission threshold from the predictor."
), size=10.2)
p.insert_text((W / 2 - 8, 825), "2", fontsize=9, fontname="helv")

# --- Page 3: Table 1 ---
p = doc.new_page(width=W, height=H)
heading(p, 52, "4 Comparison and limitations", 15)
textbox(p, (50, 62, 545, 120), (
    "Table 1 summarizes accuracy and energy per request. ThermoGate is slightly more accurate and uses less energy "
    "than the baseline, although the accuracy difference is within the observed variation."
), size=10.2)
textbox(p, (50, 130, 545, 165), "Table 1: Accuracy and energy per request on the three edge devices.", size=9.2, fontname="helv", color=(0.25, 0.25, 0.25))
# Draw a simple table
rows = [
    ["Method", "Accuracy (%)", "Energy (W)", "P95 latency (ms)"],
    ["Baseline", "99.1", "5.1", "82.0"],
    ["ThermoGate", "99.2", "4.8", "62.8"],
]
x0, y0, col_w, row_h = 80, 170, 108, 30
for r, row in enumerate(rows):
    for c, val in enumerate(row):
        p.draw_rect(fitz.Rect(x0 + c * col_w, y0 + r * row_h, x0 + (c + 1) * col_w, y0 + (r + 1) * row_h), color=(0.2, 0.2, 0.2), width=0.7)
        p.insert_text((x0 + c * col_w + 5, y0 + r * row_h + 19), val, fontsize=9, fontname="helv")
heading(p, 310, "5 Limitations", 15)
textbox(p, (50, 320, 545, 400), (
    "Our evaluation covers only three edge devices and three load profiles. We do not measure outdoor environments, "
    "long-term battery aging, or workloads with hard real-time guarantees. The accuracy difference of 0.1 percentage "
    "point is not statistically significant in our runs. These limitations mean the conclusions do not establish "
    "generalization beyond the tested conditions."
), size=10.2)
heading(p, 430, "6 Conclusion", 15)
textbox(p, (50, 440, 545, 520), (
    "ThermoGate shows that lightweight thermal feedback can reduce P95 inference latency while preserving accuracy "
    "on the tested edge devices. Future work should evaluate broader hardware and long-term thermal conditions."
), size=10.2)
p.insert_text((W / 2 - 8, 825), "3", fontsize=9, fontname="helv")

# --- Page 4: references (keeps page count modest) ---
p = doc.new_page(width=W, height=H)
heading(p, 52, "References", 15)
textbox(p, (50, 70, 545, 300), (
    "[1] Example Author. Thermal-aware scheduling for edge inference. Example Conference, 2024.\n\n"
    "[2] Example Author. Latency tail measurement in heterogeneous edge devices. Example Workshop, 2023.\n\n"
    "[3] Example Author. Threshold-based admission control. Example Journal, 2022."
), size=10.2)
p.insert_text((W / 2 - 8, 825), "4", fontsize=9, fontname="helv")
doc.set_metadata({"title": "ThermoGate: Thermal-Aware Scheduling for Edge Inference", "author": "Example Lab"})
doc.save(pdf_path)
doc.close()

# ---------------------------------------------------------------------------
# Template and starting deck
# ---------------------------------------------------------------------------
prs = Presentation()
prs.slide_width = Inches(13.333)
prs.slide_height = Inches(7.5)

# Add a small footer text to the starting deck cover so preservation is visible.
start = Presentation()
start.slide_width = Inches(13.333)
start.slide_height = Inches(7.5)
s = start.slides.add_slide(start.slide_layouts[0])
s.shapes.title.text = "ThermoGate — Seminar"
s.placeholders[1].text = "Starting cover page to preserve\nExample Lab · 2026"
s.notes_slide.notes_text_frame.text = "Preserved starting cover; do not overwrite."
s = start.slides.add_slide(start.slide_layouts[1])
s.shapes.title.text = "Draft outline (preserve)"
s.placeholders[1].text = "1. Motivation\n2. Method\n3. Results\n4. Limitations"
s.notes_slide.notes_text_frame.text = "Preserved outline page from the starting deck."
start.save(OUT / "starting_deck.pptx")

prs.save(OUT / "template.pptx")

case = {
    "case_id": "synthetic-thermogate-001",
    "note": "Synthetic self-test case only; not an official challenge case.",
    "task": "Create a short academic presentation from the paper, preserving the starting cover and outline.",
    "constraints": {
        "audience": "systems research group seminar",
        "time_minutes": 8,
        "max_slides": 8,
        "language": "en",
        "preserve_slides": [1, 2],
        "required_questions": ["What is the evaluation scope and main limitation?"],
    },
    "inputs": {
        "paper": "paper.pdf",
        "template": "template.pptx",
        "starting_deck": "starting_deck.pptx",
    },
    "output_contract": {
        "fields": ["case_id", "status", "deck", "evidence_map", "sources", "uncertainty", "pptx_path", "pdf_path", "preview_pngs", "slide_count", "rendering"],
        "required_files": ["slides.pptx", "preview/preview.pdf", "preview/slide-01.png", "result.json"],
    },
}
(OUT / "case.json").write_text(json.dumps(case, ensure_ascii=False, indent=2), encoding="utf-8")
(OUT / "task.md").write_text(
    "# Synthetic demo task\n\n"
    "This is a synthetic ThermoGate example used only to exercise the Paper Evidence Deck skill.\n"
    "Create an 8-minute academic talk preserving the starting cover and outline, with page-level\n"
    "evidence, speaker notes, editable figures/tables and an honest result and rendered previews.\n"
    "It is not an official Playground case and its paper is fictional.\n",
    encoding="utf-8",
)
# Copy the illustrative plan next to the inputs, making its source path portable.
plan_src = Path(__file__).resolve().parent / "synthetic_thermogate" / "deck_plan.json"
if plan_src.is_file():
    plan = json.loads(plan_src.read_text(encoding="utf-8"))
    plan["deck"]["source_paper"] = "paper.pdf"
    (BASE / "deck_plan.json").write_text(json.dumps(plan, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
print("synthetic inputs written to", OUT)
for name in ["paper.pdf", "template.pptx", "starting_deck.pptx", "case.json", "task.md", "fig2_latency.png"]:
    p = OUT / name
    print(name, p.stat().st_size)
if (BASE / "deck_plan.json").is_file():
    print("illustrative plan:", BASE / "deck_plan.json")
