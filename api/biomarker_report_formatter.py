"""Structured parser for BiomarkerReport HTML content.

Converts legacy desktop-width HTML biomarker delta reports into normalized,
mobile-ready structured data for both responsive phone previews and clean PDF export.
"""

from html import unescape
from html.parser import HTMLParser
import re
from typing import Any, Dict, List, Optional


_UNICODE_REPLACEMENTS = (
    ("\u00a0", " "),
    ("\u2014", " - "),
    ("\u2013", "-"),
    ("\u2018", "'"),
    ("\u2019", "'"),
    ("\u201c", '"'),
    ("\u201d", '"'),
    ("\u2026", "..."),
    ("\u2192", " -> "),
    ("\u2190", " <- "),
    ("\u2191", "up"),
    ("\u2193", "down"),
    ("\u0394", "Delta"),
    ("\u03b1", "alpha"),
    ("\u03b2", "beta"),
    ("\u03b3", "gamma"),
    ("\u03bc", "u"),
    ("\u03c9", "omega"),
    ("\u2264", "<="),
    ("\u2265", ">="),
    ("\u00b5", "u"),
    ("\u00d7", "x"),
)


def normalize_clinical_text(raw: str) -> str:
    """Decode HTML entities, map scientific Unicode to readable text, and collapse whitespace."""
    text = unescape(raw or "")
    for src, dst in _UNICODE_REPLACEMENTS:
        text = text.replace(src, dst)
    # Tighten repeated arrow/parenthesis spaces like "( down down )" -> "(down down)"
    text = re.sub(r"\s+", " ", text).strip()
    text = re.sub(r"\(\s+", "(", text)
    text = re.sub(r"\s+\)", ")", text)
    return text


def _split_label_detail(text: str, strong_prefix: str = "") -> Dict[str, str]:
    clean = normalize_clinical_text(text)
    lead = normalize_clinical_text(strong_prefix).rstrip(":").strip()
    if lead and clean.lower().startswith(lead.lower()):
        rest = clean[len(lead):].lstrip(" :|-").strip()
        if rest:
            return {"label": lead, "detail": rest}
    if ":" in clean:
        left, right = clean.split(":", 1)
        if 1 <= len(left.strip()) <= 80 and right.strip():
            return {"label": left.strip(), "detail": right.strip()}
    return {"label": "", "detail": clean}


def _tone_from_classes(classes: List[str], trajectory_text: str) -> str:
    joined = " ".join(classes).lower()
    if "trend-spike" in joined:
        return "spike"
    if "trend-up" in joined:
        return "up"
    if "trend-down" in joined:
        return "down"
    if "trend-stable" in joined:
        return "stable"

    lower = trajectory_text.lower()
    if any(k in lower for k in ("spike", "surge", "high", "elevated")):
        return "spike"
    if any(k in lower for k in ("increase", "upward", "rebound", "+")):
        return "up"
    if any(k in lower for k in ("decrease", "down", "clearance", "drop", "deplet", "-")):
        return "down"
    if "stable" in lower:
        return "stable"
    return "neutral"


class _ReportHTMLParser(HTMLParser):
    """Lightweight stdlib HTML parser that extracts headings, lists, paragraphs, and tables."""

    def __init__(self) -> None:
        super().__init__(convert_charrefs=False)
        self.skip_depth = 0
        self.in_title = False
        self.doc_title_parts: List[str] = []

        self.blocks: List[Dict[str, Any]] = []
        self.in_timeline_card = False
        self.timeline_div_depth = 0

        # Active heading / paragraph / list item buffers
        self.active_block_tag: Optional[str] = None
        self.active_text: List[str] = []
        self.active_strong: List[str] = []
        self.in_strong = False
        self.in_list_stack: List[str] = []
        self.current_list_items: Optional[List[Dict[str, str]]] = None

        # Active table state
        self.in_table = False
        self.in_thead = False
        self.current_table: Optional[Dict[str, Any]] = None
        self.current_row: Optional[List[Dict[str, Any]]] = None
        self.current_cell: Optional[Dict[str, Any]] = None
        self.in_small = False
        self.in_badge = False

    def handle_starttag(self, tag: str, attrs: List[tuple]) -> None:
        tag = tag.lower()
        attr_map = {k.lower(): (v or "") for k, v in attrs}
        classes = attr_map.get("class", "").split()

        if tag in ("style", "script"):
            self.skip_depth += 1
            return
        if self.skip_depth > 0:
            return

        if tag == "title":
            self.in_title = True
            return

        if tag == "div":
            if "timeline-card" in classes:
                self.in_timeline_card = True
                self.timeline_div_depth = 1
            elif self.in_timeline_card:
                self.timeline_div_depth += 1
            return

        if tag == "table":
            self.in_table = True
            self.current_table = {"type": "table", "headers": [], "rows": []}
            return

        if self.in_table:
            if tag == "thead":
                self.in_thead = True
            elif tag == "tr":
                self.current_row = []
            elif tag in ("th", "td"):
                self.current_cell = {
                    "is_header": tag == "th" or self.in_thead,
                    "parts": [],
                    "strong": [],
                    "small": [],
                    "badge_text": [],
                    "badge_classes": [],
                }
            elif tag == "br" and self.current_cell is not None:
                self.current_cell["parts"].append("\n")
            elif tag in ("strong", "b") and self.current_cell is not None:
                self.in_strong = True
            elif tag == "small" and self.current_cell is not None:
                self.in_small = True
            elif tag == "span" and self.current_cell is not None and (
                "badge" in classes or any(c.startswith("trend-") for c in classes)
            ):
                self.in_badge = True
                self.current_cell["badge_classes"].extend(classes)
            return

        if tag in ("h1", "h2", "h3", "p"):
            self.active_block_tag = tag
            self.active_text = []
            self.active_strong = []
            self.in_strong = False
        elif tag in ("ul", "ol"):
            self.in_list_stack.append(tag)
            if self.current_list_items is None:
                self.current_list_items = []
        elif tag == "li":
            self.active_block_tag = "li"
            self.active_text = []
            self.active_strong = []
            self.in_strong = False
        elif tag in ("strong", "b") and self.active_block_tag is not None:
            self.in_strong = True
        elif tag == "br" and self.active_block_tag is not None:
            self.active_text.append(" ")

    def handle_endtag(self, tag: str) -> None:
        tag = tag.lower()
        if tag in ("style", "script"):
            self.skip_depth = max(0, self.skip_depth - 1)
            return
        if self.skip_depth > 0:
            return

        if tag == "title":
            self.in_title = False
            return

        if tag == "div" and self.in_timeline_card:
            self.timeline_div_depth -= 1
            if self.timeline_div_depth <= 0:
                self.in_timeline_card = False
                self.timeline_div_depth = 0
            return

        if self.in_table:
            if tag == "thead":
                self.in_thead = False
            elif tag in ("strong", "b"):
                self.in_strong = False
            elif tag == "small":
                self.in_small = False
            elif tag == "span" and self.in_badge:
                self.in_badge = False
            elif tag in ("th", "td") and self.current_cell is not None and self.current_row is not None:
                self.current_row.append(self.current_cell)
                self.current_cell = None
                self.in_strong = False
                self.in_small = False
                self.in_badge = False
            elif tag == "tr" and self.current_row is not None and self.current_table is not None:
                if self.current_row:
                    if all(c["is_header"] for c in self.current_row) and not self.current_table["headers"]:
                        self.current_table["headers"] = [
                            normalize_clinical_text("".join(c["parts"])) for c in self.current_row
                        ]
                    else:
                        self.current_table["rows"].append(self.current_row)
                self.current_row = None
            elif tag == "table" and self.current_table is not None:
                self.blocks.append(self.current_table)
                self.current_table = None
                self.in_table = False
                self.in_thead = False
            return

        if tag in ("strong", "b"):
            self.in_strong = False
        elif tag == "li" and self.active_block_tag == "li":
            raw_text = "".join(self.active_text)
            strong_lead = "".join(self.active_strong)
            if normalize_clinical_text(raw_text):
                if self.current_list_items is None:
                    self.current_list_items = []
                self.current_list_items.append(_split_label_detail(raw_text, strong_lead))
            self.active_block_tag = None
            self.active_text = []
            self.active_strong = []
        elif tag in ("ul", "ol") and self.in_list_stack:
            self.in_list_stack.pop()
            if not self.in_list_stack and self.current_list_items is not None:
                if self.current_list_items:
                    self.blocks.append(
                        {
                            "type": "timeline" if self.in_timeline_card else "list",
                            "items": self.current_list_items,
                        }
                    )
                self.current_list_items = None
        elif tag in ("h1", "h2", "h3", "p") and self.active_block_tag == tag:
            text = normalize_clinical_text("".join(self.active_text))
            if text:
                self.blocks.append({"type": tag, "text": text})
            self.active_block_tag = None
            self.active_text = []
            self.active_strong = []

    def _append_chunk(self, chunk: str) -> None:
        if self.skip_depth > 0:
            return
        if self.in_title:
            self.doc_title_parts.append(chunk)
            return
        if self.in_table and self.current_cell is not None:
            self.current_cell["parts"].append(chunk)
            if self.in_strong and not self.in_small:
                self.current_cell["strong"].append(chunk)
            if self.in_small:
                self.current_cell["small"].append(chunk)
            if self.in_badge:
                self.current_cell["badge_text"].append(chunk)
            return
        if self.active_block_tag is not None:
            self.active_text.append(chunk)
            if self.in_strong and not self.active_strong:
                self.active_strong.append(chunk)
            elif self.in_strong:
                self.active_strong.append(chunk)

    def handle_data(self, data: str) -> None:
        self._append_chunk(data)

    def handle_entityref(self, name: str) -> None:
        self._append_chunk(f"&{name};")

    def handle_charref(self, name: str) -> None:
        self._append_chunk(f"&#{name};")


def _cell_text(cell: Dict[str, Any]) -> str:
    return normalize_clinical_text("".join(cell.get("parts", [])))


def _parse_delta_table(headers: List[str], rows: List[List[Dict[str, Any]]]) -> List[Dict[str, Any]]:
    deltas: List[Dict[str, Any]] = []
    lower_headers = [h.lower() for h in headers]

    # Identify trajectory and significance columns dynamically
    traj_idx: Optional[int] = None
    sig_idx: Optional[int] = None
    for idx, h in enumerate(lower_headers):
        if idx == 0:
            continue
        if traj_idx is None and any(k in h for k in ("trajectory", "delta", "trend", "change")):
            traj_idx = idx
        elif sig_idx is None and any(k in h for k in ("significance", "interpretation", "meaning", "clinical", "notes")):
            sig_idx = idx

    if sig_idx is None and len(headers) >= 4:
        sig_idx = len(headers) - 1
    if traj_idx is None and len(headers) >= 4:
        traj_idx = sig_idx - 1 if sig_idx and sig_idx >= 2 else None

    reading_indices = [
        i for i in range(1, len(headers)) if i not in (traj_idx, sig_idx)
    ]

    for row in rows:
        if not row:
            continue
        first_cell = row[0]
        raw_lines = [normalize_clinical_text(line) for line in "".join(first_cell["parts"]).split("\n")]
        raw_lines = [line for line in raw_lines if line]
        strong_name = normalize_clinical_text("".join(first_cell.get("strong", [])))
        small_sub = normalize_clinical_text("".join(first_cell.get("small", [])))

        name = strong_name or (raw_lines[0] if raw_lines else _cell_text(first_cell))
        subtitle = small_sub
        if not subtitle and len(raw_lines) > 1:
            subtitle = " ".join(raw_lines[1:])

        readings = []
        for idx in reading_indices:
            if idx < len(row):
                val = _cell_text(row[idx])
                if val:
                    readings.append(
                        {
                            "label": headers[idx] if idx < len(headers) else f"Test {len(readings) + 1}",
                            "value": val,
                        }
                    )

        trajectory = ""
        tone = "neutral"
        if traj_idx is not None and traj_idx < len(row):
            t_cell = row[traj_idx]
            trajectory = normalize_clinical_text("".join(t_cell.get("badge_text", []))) or _cell_text(t_cell)
            tone = _tone_from_classes(t_cell.get("badge_classes", []), trajectory)

        significance = ""
        if sig_idx is not None and sig_idx < len(row):
            significance = _cell_text(row[sig_idx])

        deltas.append(
            {
                "name": name,
                "subtitle": subtitle,
                "readings": readings,
                "trajectory": trajectory,
                "tone": tone,
                "significance": significance,
            }
        )
    return deltas


def _parse_plan_table(
    title: str,
    kind: str,
    rationale: str,
    headers: List[str],
    rows: List[List[Dict[str, Any]]],
) -> Dict[str, Any]:
    parsed_rows: List[Dict[str, Any]] = []
    for row in rows:
        if not row:
            continue
        day = _cell_text(row[0])
        fields = []
        for idx in range(1, len(row)):
            val = _cell_text(row[idx])
            if not val:
                continue
            lbl = headers[idx] if idx < len(headers) else f"Detail {idx}"
            fields.append({"label": lbl, "value": val})
        parsed_rows.append({"day": day, "fields": fields})
    return {
        "kind": kind,
        "title": title,
        "rationale": rationale,
        "headers": headers,
        "rows": parsed_rows,
    }


def parse_biomarker_report_html(raw_html: str) -> Dict[str, Any]:
    """Parse stored BiomarkerReport HTML into structured phone- and PDF-ready sections."""
    source = raw_html or ""
    parser = _ReportHTMLParser()
    parser.feed(source)
    parser.close()

    title = normalize_clinical_text("".join(parser.doc_title_parts))
    timeline: List[Dict[str, str]] = []
    deltas: List[Dict[str, Any]] = []
    insights_title = "Insights from Metabolomics Research"
    insights_intro: List[str] = []
    insights: List[Dict[str, str]] = []
    plan_sections: List[Dict[str, Any]] = []
    summary_paragraphs: List[str] = []

    current_heading = ""
    pending_rationale = ""

    for block in parser.blocks:
        btype = block["type"]
        if btype == "h1":
            if not title or title == "Biomarker Delta Report":
                title = block["text"]
            else:
                title = block["text"]
            current_heading = block["text"]
            pending_rationale = ""
            continue

        if btype in ("h2", "h3"):
            current_heading = block["text"]
            pending_rationale = ""
            if any(k in current_heading.lower() for k in ("insight", "research", "metabolomics")):
                insights_title = current_heading
            continue

        heading_lower = current_heading.lower()

        if btype == "timeline":
            timeline.extend(block["items"])
            continue

        if btype == "list":
            if "timeline" in heading_lower and not timeline:
                timeline.extend(block["items"])
            elif any(k in heading_lower for k in ("insight", "research", "metabolomics")) or not insights:
                insights.extend(block["items"])
            else:
                for item in block["items"]:
                    joined = f"{item['label']}: {item['detail']}" if item["label"] else item["detail"]
                    summary_paragraphs.append(joined)
            continue

        if btype == "p":
            if any(k in heading_lower for k in ("diet", "exercise", "activity")):
                pending_rationale = (
                    f"{pending_rationale} {block['text']}".strip() if pending_rationale else block["text"]
                )
            elif any(k in heading_lower for k in ("insight", "research", "metabolomics")):
                insights_intro.append(block["text"])
            else:
                summary_paragraphs.append(block["text"])
            continue

        if btype == "table":
            headers = block.get("headers", [])
            rows = block.get("rows", [])
            headers_joined = " ".join(h.lower() for h in headers)

            is_delta = (
                "delta" in heading_lower
                or "biomarker" in headers_joined
                or "trajectory" in headers_joined
            )
            if is_delta and not deltas:
                deltas = _parse_delta_table(headers, rows)
                pending_rationale = ""
                continue

            if "diet" in heading_lower or "breakfast" in headers_joined:
                plan_kind = "diet"
                plan_title = current_heading or "Weekly Diet Plan"
            elif "exercise" in heading_lower or "workout" in headers_joined or "activity" in heading_lower:
                plan_kind = "exercise"
                plan_title = current_heading or "Weekly Exercise Plan"
            else:
                plan_kind = "table"
                plan_title = current_heading or "Clinical Table"

            plan_sections.append(
                _parse_plan_table(plan_title, plan_kind, pending_rationale, headers, rows)
            )
            pending_rationale = ""

    # Plain-text fallback when HTML had no recognized tags
    if not any((timeline, deltas, insights, plan_sections, summary_paragraphs)) and source.strip():
        stripped = normalize_clinical_text(re.sub(r"<[^>]+>", " ", source))
        if stripped:
            summary_paragraphs.append(stripped)

    return {
        "title": title or "Biomarker Delta Report",
        "timeline": timeline,
        "deltas": deltas,
        "insights_title": insights_title,
        "insights_intro": insights_intro,
        "insights": insights,
        "plan_sections": plan_sections,
        "summary_paragraphs": summary_paragraphs,
    }
