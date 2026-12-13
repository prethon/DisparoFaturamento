"""Extração de dados dos PDFs de vendas e geração de resumo executivo para WhatsApp."""

from __future__ import annotations

import calendar
import logging
import re
from dataclasses import dataclass
from datetime import date, timedelta
from pathlib import Path
from typing import Any

from pypdf import PdfReader

from src.erp_downloader import ReportArtifact

_BR_NUMBER_RE = re.compile(r"\d{1,3}(?:\.\d{3})*,\d{2}|\d+,\d{2}")
_FILIAL_RE = re.compile(r"FILIAL:\s*(.+)")


@dataclass(frozen=True)
class BranchSales:
    """Totais extraídos de uma filial no relatório PDF."""

    name: str
    total_sales: float
    cash: float
    card: float


@dataclass(frozen=True)
class ReportSummaryData:
    """Dados consolidados de um relatório PDF."""

    branches: list[BranchSales]
    grand_total: float


def _parse_br_float(value_str: str) -> float:
    """Converte número no formato brasileiro (1.234,56) para float."""
    return float(value_str.replace(".", "").replace(",", "."))


def _format_brl(value: float) -> str:
    """Formata float para moeda brasileira (R$ 1.234,56)."""
    formatted = f"{value:,.2f}".replace(",", "X").replace(".", ",").replace("X", ".")
    return f"R$ {formatted}"


def _extract_pdf_text(pdf_path: Path) -> str:
    """Extrai o texto completo de todas as páginas de um PDF."""
    reader = PdfReader(str(pdf_path))
    return "\n".join((page.extract_text() or "") for page in reader.pages)


def parse_sales_pdf_text(text: str) -> ReportSummaryData:
    """Interpreta o texto do relatório 'Vendas por Data' (Trier) por filial."""
    lines = [line.strip() for line in text.splitlines() if line.strip()]
    branches: list[BranchSales] = []
    current_branch: str | None = None
    grand_total_explicit: float | None = None

    idx = 0
    while idx < len(lines):
        line = lines[idx]

        filial_match = _FILIAL_RE.search(line)
        if filial_match:
            current_branch = filial_match.group(1).strip()
            idx += 1
            continue

        if "TOTAL FILIAL" in line.upper() and current_branch:
            # Os números podem estar na mesma linha ou na linha seguinte
            nums = _BR_NUMBER_RE.findall(line)
            if len(nums) < 7 and idx + 1 < len(lines):
                nums = _BR_NUMBER_RE.findall(lines[idx + 1])

            if len(nums) >= 7:
                cash = _parse_br_float(nums[0])
                card = _parse_br_float(nums[5])
                total_sales = _parse_br_float(nums[6])
                branches.append(BranchSales(name=current_branch, total_sales=total_sales, cash=cash, card=card))
            current_branch = None
            idx += 1
            continue

        if "TOTAL GERAL" in line.upper():
            nums = _BR_NUMBER_RE.findall(line)
            if len(nums) < 7 and idx + 1 < len(lines):
                nums = _BR_NUMBER_RE.findall(lines[idx + 1])
            if len(nums) >= 7:
                grand_total_explicit = _parse_br_float(nums[6])

        idx += 1

    grand_total = (
        grand_total_explicit
        if grand_total_explicit is not None
        else sum(branch.total_sales for branch in branches)
    )
    return ReportSummaryData(branches=branches, grand_total=grand_total)


def _short_branch_name(full_name: str) -> str:
    """Encurta o nome da filial para exibição limpa no WhatsApp."""
    # Ex.: "1 F01 - NORTEFARMA - COHATRAC" -> "F01 - COHATRAC"
    cleaned = re.sub(r"^\d+\s+", "", full_name).strip()
    cleaned = cleaned.replace("NORTEFARMA - ", "").replace("NORTE FARMA - ", "")
    return cleaned


def build_executive_summary(
    artifacts: list[ReportArtifact],
    settings: dict[str, Any],
    logger: logging.Logger,
    reference_date: date | None = None,
) -> str | None:
    """Gera texto de resumo executivo a partir dos PDFs baixados (ou None se desativado/indisponível)."""
    summary_cfg = settings.get("summary", {})
    if not bool(summary_cfg.get("enabled", True)):
        return None

    top_n = max(1, int(summary_cfg.get("top_n", 3)))
    alert_zero = bool(summary_cfg.get("alert_zero_sales", False))
    ignore_zero_in_ranking = bool(summary_cfg.get("ignore_zero_in_ranking", True))

    by_key = {item.key: item for item in artifacts}
    daily_artifact = by_key.get("diario") or (artifacts[0] if artifacts else None)
    monthly_artifact = by_key.get("mensal")

    if daily_artifact is None:
        return None

    try:
        daily_data = parse_sales_pdf_text(_extract_pdf_text(daily_artifact.pdf_path))
        monthly_data = (
            parse_sales_pdf_text(_extract_pdf_text(monthly_artifact.pdf_path))
            if monthly_artifact is not None
            else None
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("Não foi possível extrair resumo do PDF: %s", exc)
        return None

    if not daily_data.branches and daily_data.grand_total <= 0:
        logger.warning("Layout do PDF não reconhecido para resumo automático; enviando apenas os PDFs.")
        return None

    today = reference_date or date.today()
    yesterday = today - timedelta(days=1)
    days_in_month = calendar.monthrange(yesterday.year, yesterday.month)[1]
    elapsed_days = yesterday.day

    lines: list[str] = [
        f"*Resumo de Faturamento - {daily_artifact.period_label}*",
        "",
        f"• *Total do dia ({yesterday.strftime('%d/%m')}):* {_format_brl(daily_data.grand_total)}",
    ]

    if monthly_data is not None:
        lines.append(f"• *Acumulado do mês:* {_format_brl(monthly_data.grand_total)}")
        if elapsed_days > 0:
            projection = (monthly_data.grand_total / elapsed_days) * days_in_month
            lines.append(
                f"• *Projeção do mês ({days_in_month}d):* {_format_brl(projection)}"
            )

    if daily_data.branches:
        ranking_pool = (
            [b for b in daily_data.branches if b.total_sales > 0]
            if ignore_zero_in_ranking
            else daily_data.branches
        )
        ranked = sorted(ranking_pool, key=lambda b: b.total_sales, reverse=True)
        if ranked:
            lines.append("")
            lines.append(f"*Top {min(top_n, len(ranked))} Filiais (Dia):*")
            for pos, branch in enumerate(ranked[:top_n], start=1):
                lines.append(f"{pos}. {_short_branch_name(branch.name)}: {_format_brl(branch.total_sales)}")

            if len(ranked) > top_n:
                lines.append("")
                lines.append(f"*Menores {min(top_n, len(ranked))} Filiais (Dia):*")
                for branch in reversed(ranked[-top_n:]):
                    lines.append(f"• {_short_branch_name(branch.name)}: {_format_brl(branch.total_sales)}")

        if alert_zero:
            zero_branches = [b for b in daily_data.branches if b.total_sales <= 0]
            if zero_branches:
                lines.append("")
                lines.append("*Alerta - Filiais sem venda no dia:*")
                for branch in zero_branches:
                    lines.append(f"⚠️ {_short_branch_name(branch.name)}")

    return "\n".join(lines)
