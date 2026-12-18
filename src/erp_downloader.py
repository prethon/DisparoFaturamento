"""Módulo responsável por acessar o ERP web, gerar e validar múltiplos relatórios em PDF."""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta
from pathlib import Path
from typing import Any

from playwright.sync_api import (
    BrowserContext,
    Download,
    Locator,
    Page,
    TimeoutError as PlaywrightTimeoutError,
    sync_playwright,
)

from src.config import ErpCredentials, ProjectPaths


class ErpDownloadError(RuntimeError):
    """Erro específico durante o fluxo de automação ou validação no ERP."""


@dataclass(frozen=True)
class ReportArtifact:
    """Representa um relatório PDF baixado e validado."""

    key: str
    label: str
    period_label: str
    pdf_path: Path


def _save_error_screenshot(page: Page | None, logs_dir: Path, logger: logging.Logger) -> None:
    """Captura screenshot de diagnóstico em logs/ caso ocorra falha no ERP."""
    if page is None:
        return
    try:
        timestamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
        screenshot_path = logs_dir / f"erro_erp_{timestamp}.png"
        page.screenshot(path=str(screenshot_path), full_page=True)
        logger.error("Screenshot de erro do ERP salvo em: %s", screenshot_path)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Não foi possível salvar screenshot de erro do ERP: %s", exc)


def _resolve_locator(page: Page, target: str | dict[str, Any]) -> Locator:
    """Resolve um seletor simples (string CSS/Playwright) ou descritor estruturado (role/filter)."""
    if isinstance(target, str):
        return page.locator(target).first

    if not isinstance(target, dict):
        raise ErpDownloadError(f"Formato de seletor inválido: {target!r}")

    if "group" in target and "label" in target:
        locator = page.get_by_role("group", name=str(target["group"]), exact=True).get_by_label(
            str(target["label"])
        )
    elif "role" in target:
        role = str(target["role"])
        name = target.get("name")
        exact = bool(target.get("exact", False))
        locator = page.get_by_role(role, name=name, exact=exact)  # type: ignore[arg-type]
    elif "selector" in target:
        locator = page.locator(str(target["selector"]))
        if "has_text_regex" in target:
            pattern = re.compile(str(target["has_text_regex"]))
            locator = locator.filter(has_text=pattern)
        elif "has_text" in target:
            locator = locator.filter(has_text=str(target["has_text"]))
    else:
        raise ErpDownloadError(f"Seletor estruturado precisa de 'role' ou 'selector': {target!r}")

    nth = target.get("nth")
    if nth is not None:
        return locator.nth(int(nth))
    return locator.first


def _execute_step(page: Page, step: dict[str, Any], timeout_ms: int, logger: logging.Logger) -> None:
    """Executa uma ação configurável (click, check, fill, select) na página."""
    action = str(step.get("action", "click")).lower()
    desc = str(step.get("description") or step.get("name") or step)
    locator = _resolve_locator(page, step.get("target", step))
    locator.wait_for(state="visible", timeout=timeout_ms)

    logger.info("Executando ação '%s': %s", action, desc)
    if action == "click":
        locator.click(timeout=timeout_ms)
    elif action == "check":
        locator.check(timeout=timeout_ms)
    elif action == "uncheck":
        locator.uncheck(timeout=timeout_ms)
    elif action == "fill":
        locator.fill(str(step.get("value", "")), timeout=timeout_ms)
        if step.get("press"):
            locator.press(str(step["press"]), timeout=timeout_ms)
    elif action == "press":
        locator.press(str(step.get("value", "")), timeout=timeout_ms)
    elif action == "select":
        locator.select_option(str(step.get("value", "")), timeout=timeout_ms)
    else:
        raise ErpDownloadError(f"Ação não suportada '{action}' em: {desc}")


def _resolve_date_range(date_mode: str, reference_date: date | None = None) -> tuple[date, date]:
    """Calcula o intervalo de datas conforme o modo ('yesterday' ou 'month_to_yesterday')."""
    today = reference_date or date.today()
    yesterday = today - timedelta(days=1)

    if date_mode == "yesterday":
        return yesterday, yesterday
    if date_mode == "month_to_yesterday":
        month_start = yesterday.replace(day=1)
        return month_start, yesterday

    raise ErpDownloadError(f"Modo de data desconhecido: '{date_mode}'. Use 'yesterday' ou 'month_to_yesterday'.")


def _fill_date_field(page: Page, target: str | dict[str, Any], date_str: str, timeout_ms: int) -> None:
    """Preenche campo de data (DD/MM/YYYY) mesmo se houver datepicker acoplado."""
    locator = _resolve_locator(page, target)
    locator.wait_for(state="visible", timeout=timeout_ms)
    locator.click(timeout=timeout_ms)
    # Remove atributo readonly temporariamente se o input do ERP travar digitação direta
    try:
        locator.evaluate("el => el.removeAttribute('readonly')")
    except Exception:  # noqa: BLE001
        pass
    locator.fill(date_str, timeout=timeout_ms)
    locator.press("Tab")
    page.keyboard.press("Escape")


def _validate_pdf(file_path: Path) -> None:
    """Valida se o arquivo existe, possui extensão .pdf, não está vazio e tem assinatura %PDF."""
    if not file_path.exists():
        raise ErpDownloadError(f"Arquivo baixado não encontrado: {file_path}")

    if file_path.suffix.lower() != ".pdf":
        raise ErpDownloadError(f"Extensão inválida (esperado .pdf): {file_path.name}")

    size_bytes = file_path.stat().st_size
    if size_bytes <= 0:
        raise ErpDownloadError(f"O arquivo PDF baixado está vazio (0 bytes): {file_path.name}")

    with file_path.open("rb") as pdf_file:
        header = pdf_file.read(5)
    if header != b"%PDF-":
        raise ErpDownloadError(
            f"O arquivo baixado não possui cabeçalho PDF válido (%PDF-): {file_path.name}"
        )


def _build_target_pdf_path(
    downloads_dir: Path,
    pattern: str,
    report_key: str,
    start_dt: date,
    end_dt: date,
) -> Path:
    """Gera o caminho final previsível para o PDF usando a data/período real do relatório."""
    if pattern in ("vendas_{tipo}_{timestamp}.pdf", "relatorio_{timestamp}.pdf"):
        pattern = "vendas_{tipo}_{periodo}.pdf"

    timestamp = datetime.now().strftime("%Y-%m-%d_%H%M%S")
    start_slug = start_dt.strftime("%d-%m-%Y")
    end_slug = end_dt.strftime("%d-%m-%Y")
    periodo = start_slug if start_dt == end_dt else f"{start_slug}_a_{end_slug}"

    filename = pattern.format(timestamp=timestamp, tipo=report_key, periodo=periodo)
    if not filename.lower().endswith(".pdf"):
        filename = f"{filename}.pdf"
    return downloads_dir / filename


def _capture_pdf_from_popup(
    context: BrowserContext,
    page: Page,
    generate_target: str | dict[str, Any],
    target_path: Path,
    dl_timeout: int,
    logger: logging.Logger,
) -> None:
    """Clica no botão de gerar, captura o popup/download/resposta PDF e salva o arquivo."""
    btn = _resolve_locator(page, generate_target)
    btn.wait_for(state="visible", timeout=dl_timeout)

    captured_downloads: list[Download] = []
    captured_pdf_bytes: list[bytes] = []

    def _on_download(dl: Download) -> None:
        captured_downloads.append(dl)

    def _on_new_page(new_page: Page) -> None:
        new_page.on("download", _on_download)

    def _on_response(resp: Any) -> None:
        try:
            ctype = (resp.headers.get("content-type") or "").lower()
            if "application/pdf" in ctype or resp.url.lower().endswith(".pdf"):
                body = resp.body()
                if body.startswith(b"%PDF-"):
                    captured_pdf_bytes.append(body)
        except Exception:  # noqa: BLE001
            pass

    page.on("download", _on_download)
    context.on("page", _on_new_page)
    context.on("response", _on_response)

    popup: Page | None = None
    try:
        with page.expect_popup(timeout=dl_timeout) as popup_info:
            btn.click(timeout=dl_timeout)
        popup = popup_info.value

        # Aguarda até que chegue um download, bytes PDF na rede ou URL real no popup
        elapsed_ms = 0
        step_ms = 300
        while elapsed_ms < dl_timeout:
            if captured_downloads:
                captured_downloads[0].save_as(str(target_path))
                logger.info("PDF capturado via evento de download do navegador.")
                return

            if captured_pdf_bytes:
                target_path.write_bytes(captured_pdf_bytes[0])
                logger.info("PDF capturado via resposta de rede (%d bytes).", len(captured_pdf_bytes[0]))
                return

            try:
                pdf_url = popup.url
            except Exception:  # noqa: BLE001
                pdf_url = ""

            if pdf_url and not pdf_url.startswith("about:blank"):
                logger.info("Popup do relatório aberto em: %s", pdf_url)
                response = context.request.get(pdf_url, timeout=dl_timeout)
                body = response.body()
                if body.startswith(b"%PDF-"):
                    target_path.write_bytes(body)
                    return

            page.wait_for_timeout(step_ms)
            elapsed_ms += step_ms

        raise ErpDownloadError(
            f"Timeout ({dl_timeout}ms) aguardando o PDF do popup (URL final: '{popup.url if popup else ''}')."
        )
    finally:
        try:
            page.remove_listener("download", _on_download)
            context.remove_listener("page", _on_new_page)
            context.remove_listener("response", _on_response)
        except Exception:  # noqa: BLE001
            pass
        if popup is not None:
            try:
                popup.close()
            except Exception:  # noqa: BLE001
                pass


def _capture_pdf_from_download(
    page: Page,
    generate_target: str | dict[str, Any],
    target_path: Path,
    dl_timeout: int,
) -> None:
    """Clica no botão de gerar e aguarda download direto via expect_download."""
    btn = _resolve_locator(page, generate_target)
    btn.wait_for(state="visible", timeout=dl_timeout)

    with page.expect_download(timeout=dl_timeout) as download_info:
        btn.click(timeout=dl_timeout)

    download: Download = download_info.value
    download.save_as(str(target_path))


def download_erp_reports(
    paths: ProjectPaths,
    settings: dict[str, Any],
    credentials: ErpCredentials,
    logger: logging.Logger,
    headless: bool = True,
) -> list[ReportArtifact]:
    """Executa login no ERP, navega até a tela de relatórios e baixa todos os relatórios configurados."""
    erp_cfg = settings.get("erp", {})
    output_cfg = settings.get("output", {})
    selectors = erp_cfg.get("selectors", {})
    timeouts = erp_cfg.get("timeouts", {})

    erp_url = str(erp_cfg.get("url", "")).strip()
    if not erp_url:
        raise ErpDownloadError("URL do ERP não configurada em config/settings.yaml (erp.url).")

    nav_timeout = max(90000, int(timeouts.get("navigation_ms", 90000)))
    elem_timeout = max(20000, int(timeouts.get("element_ms", 20000)))
    dl_timeout = max(60000, int(timeouts.get("download_ms", 60000)))
    filename_pattern = str(output_cfg.get("filename_pattern", "relatorio_{tipo}_{timestamp}.pdf"))
    download_mode = str(erp_cfg.get("download_mode", "popup")).lower()

    reports_cfg = erp_cfg.get("reports")
    if not reports_cfg:
        # Compatibilidade caso ainda exista configuração de relatório único
        reports_cfg = [{"key": "geral", "label": "Relatório", "date_mode": "yesterday"}]

    page: Page | None = None
    artifacts: list[ReportArtifact] = []

    with sync_playwright() as playwright:
        try:
            logger.info("Iniciando navegador para acessar o ERP (headless=%s)...", headless)
            browser = playwright.chromium.launch(headless=headless)
            context = browser.new_context(accept_downloads=True)
            page = context.new_page()
            page.set_default_timeout(elem_timeout)
            page.set_default_navigation_timeout(nav_timeout)

            # 1. Acesso e login em tela única
            logger.info("Acessando URL do ERP: %s", erp_url)
            page.goto(erp_url, wait_until="domcontentloaded")
            page.wait_for_load_state("networkidle")

            username_target = selectors.get("username_input")
            password_target = selectors.get("password_input")
            login_btn_target = selectors.get("login_button")
            post_login_target = selectors.get("post_login_indicator")

            if not (username_target and password_target and login_btn_target):
                raise ErpDownloadError("Seletores de login incompletos em config/settings.yaml.")

            logger.info("Preenchendo credenciais de login em tela única...")
            user_loc = _resolve_locator(page, username_target)
            user_loc.wait_for(state="visible", timeout=elem_timeout)
            user_loc.fill(credentials.username)

            pass_loc = _resolve_locator(page, password_target)
            pass_loc.fill(credentials.password)

            login_loc = _resolve_locator(page, login_btn_target)
            login_loc.click()

            if post_login_target:
                _resolve_locator(page, post_login_target).wait_for(state="visible", timeout=nav_timeout)
            else:
                page.wait_for_load_state("networkidle")

            logger.info("Login no ERP concluído com sucesso.")

            # 2. Navegação até a tela de relatórios
            report_url = str(erp_cfg.get("report_url", "")).strip()
            if report_url:
                logger.info("Navegando diretamente para a tela de relatórios: %s", report_url)
                page.goto(report_url, wait_until="domcontentloaded")
                page.wait_for_load_state("networkidle")
            else:
                for step in selectors.get("menu_steps", []):
                    _execute_step(page, step, elem_timeout, logger)
                    try:
                        page.wait_for_load_state("networkidle", timeout=8000)
                    except PlaywrightTimeoutError:
                        pass

            # 3. Opções fixas da tela de relatório (ex.: Filiais, Dados II, Relatório Resumido)
            for option_step in selectors.get("report_options_steps", []):
                _execute_step(page, option_step, elem_timeout, logger)

            start_date_target = selectors.get("start_date_input")
            end_date_target = selectors.get("end_date_input")
            generate_target = selectors.get("generate_button")
            if not generate_target:
                raise ErpDownloadError("Seletor 'generate_button' não configurado em config/settings.yaml.")

            # 4. Geração e download de cada relatório configurado (ex.: dia anterior e acumulado do mês)
            for report in reports_cfg:
                key = str(report.get("key", "relatorio"))
                label = str(report.get("label", key))
                date_mode = str(report.get("date_mode", "yesterday"))

                start_dt, end_dt = _resolve_date_range(date_mode)
                start_str = start_dt.strftime("%d/%m/%Y")
                end_str = end_dt.strftime("%d/%m/%Y")
                period_label = start_str if start_str == end_str else f"{start_str} a {end_str}"

                logger.info("Gerando relatório '%s' (%s)...", label, period_label)

                if start_date_target:
                    _fill_date_field(page, start_date_target, start_str, elem_timeout)
                if end_date_target:
                    _fill_date_field(page, end_date_target, end_str, elem_timeout)

                target_path = _build_target_pdf_path(
                    paths.downloads_dir, filename_pattern, key, start_dt, end_dt
                )

                if download_mode == "popup":
                    _capture_pdf_from_popup(context, page, generate_target, target_path, dl_timeout, logger)
                else:
                    _capture_pdf_from_download(page, generate_target, target_path, dl_timeout)

                _validate_pdf(target_path)
                logger.info(
                    "PDF '%s' validado com sucesso (%s, %d bytes).",
                    label,
                    target_path.name,
                    target_path.stat().st_size,
                )
                artifacts.append(
                    ReportArtifact(
                        key=key,
                        label=label,
                        period_label=period_label,
                        pdf_path=target_path,
                    )
                )

            context.close()
            browser.close()
            return artifacts

        except PlaywrightTimeoutError as exc:
            _save_error_screenshot(page, paths.logs_dir, logger)
            raise ErpDownloadError(f"Timeout durante automação no ERP: {exc}") from exc
        except ErpDownloadError:
            _save_error_screenshot(page, paths.logs_dir, logger)
            raise
        except Exception as exc:
            _save_error_screenshot(page, paths.logs_dir, logger)
            raise ErpDownloadError(f"Falha inesperada no fluxo do ERP: {exc}") from exc
